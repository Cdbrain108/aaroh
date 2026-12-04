"""Regression coverage for SQLite text reaching the opportunities renderer."""
import json
from datetime import datetime, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from db import database
from modules.dashboard_api import DashboardStore, create_dashboard_router
from modules.job_serialization import string_list
from modules.dashboard_export import sync_jobs


@pytest.mark.parametrize(('raw', 'expected'), [
    (None, []), ('null', []), ('', []), ('[]', []), (False, []), (42, []),
    ('["Python", " SQL "]', ['Python', 'SQL']),
    (json.dumps(json.dumps(['Python'])), ['Python']),
    ('Python, SQL', ['Python', 'SQL']), ('"Python"', ['Python']),
    ('{"Python":true}', []), ('[broken', []),
    (['Python', None, 4, {}, ' '], ['Python']),
])
def test_legacy_list_normalization(raw, expected):
    assert string_list(raw) == expected


def test_job_serializers_never_return_non_list_skills():
    for raw in [None, 'null', '{}', '"Python, SQL"', '[broken', '["Python"]']:
        job = database.JobPosting(job_id='posting', matched_skills=raw, missing_skills=raw,
                                  matching_projects=raw, source_urls=raw,
                                  score_explanation='[broken', evidence='false')
        for payload in [job.to_dict(), DashboardStore.job({
            'job_id': 'posting', 'matched_skills': raw, 'missing_skills': raw,
            'matching_projects': raw, 'source_urls': raw, 'score_explanation': '[broken',
        })]:
            for key in ['matched_skills', 'missing_skills', 'matching_projects', 'source_urls']:
                assert isinstance(payload[key], list)
                assert all(isinstance(value, str) for value in payload[key])


@pytest.fixture
def ledger(tmp_path, monkeypatch):
    path = tmp_path / 'jobs.sqlite'
    engine = create_engine(f'sqlite:///{path}')
    database.Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    monkeypatch.setattr(database, 'SessionLocal', factory)
    yield path, factory
    engine.dispose()


def test_upsert_normalizes_both_new_and_rediscovered_jobs(ledger):
    path, factory = ledger
    data = {'job_id': 'posting', 'title': 'AI Engineer', 'matched_skills': 'Python, SQL',
            'description':'Build AI applications using Python and SQL.', 'missing_skills': '{"bad":true}', 'matching_projects': '["Search"]'}
    database.upsert_job(data)
    assert data['matched_skills'] == 'Python, SQL'  # Caller is not mutated.
    with factory() as session:
        job = session.query(database.JobPosting).one()
        assert json.loads(job.matched_skills) == ['Python', 'SQL']
        assert json.loads(job.missing_skills) == []
    database.upsert_job({'job_id': 'posting', 'matched_skills': '["Rust"]'})
    assert database.get_job_by_id('posting')['matched_skills'] == ['Python', 'SQL']  # Unsupported import cannot invent Rust.


def test_ingest_keeps_experience_and_provenance_after_snippet_rediscovery(ledger):
    from modules.ingest import RawLead, ingest_leads
    url='https://example.com/jobs/experience-regression'
    lead=RawLead(source='official',source_url=url,title='AI Engineer',company='Example',location='India',
                 description='Develop AI applications with Python and SQL. ' * 6,
                 experience_range_raw='3-5 years',evidence={'source_url':url})
    ingest_leads([lead])
    ingest_leads([RawLead(source='official',source_url=url,title='AI Engineer',company='Example',raw_snippet='Short rediscovery')])
    with ledger[1]() as session:
        row=session.query(database.JobPosting).one()
        assert row.experience_range_raw=='3-5 years'
        assert row.eligibility_status=='INELIGIBLE'
        assert row.location=='India'
        assert json.loads(row.evidence)['source_url']==url


def test_fde_api_and_export_share_typed_records_and_verified_counts(ledger, tmp_path):
    path, factory = ledger
    with factory() as session:
        for job_id, title, track, availability in [
            ('fde-india', 'Forward Deployed Engineer', 'india', 'OPEN'),
            ('fde-global', 'AI Solutions Engineer', 'international', 'UNKNOWN'),
            ('closed', 'Forward-Deployed Engineer', 'india', 'CLOSED'),
            ('ordinary', 'Junior AI Engineer', 'india', 'OPEN'),
        ]:
            session.add(database.JobPosting(
                job_id=job_id, title=title, company='Example', location='India' if track=='india' else 'Germany', track=track,
                description='Fresh graduates welcome. Build AI applications with Python and SQL. ' * 5,
                description_source='ats_api', lead_only=False, eligibility_status='ELIGIBLE',
                availability_status=availability, selection_score=95,
                availability_checked_at=datetime.now(timezone.utc),
                job_url='https://example.com/jobs/' + job_id,
                matched_skills='"Python, SQL"', missing_skills='[broken',
                portal='lever', status='DISCOVERED',
            ))
        session.commit()
    store = DashboardStore(path)
    app = FastAPI()
    app.include_router(create_dashboard_router(store))
    with TestClient(app) as client:
        response = client.get('/api/dashboard/jobs', params={'track': 'fde', 'scope': 'all'})
        assert response.status_code == 200
        payload = response.json()
        assert payload['total'] == 1
        assert {j['job_id'] for j in payload['items']} == {'fde-india'}
        assert all(j['matched_skills'] == ['Python', 'SQL'] for j in payload['items'])
        detail = client.get('/api/dashboard/jobs/fde-india').json()
        assert detail['missing_skills'] == []
        assert detail['shortlist_ready'] is False  # Status/timestamp without source evidence cannot establish readiness.
    jobs, overview = sync_jobs(path, tmp_path / 'public')
    assert len(jobs) == 4  # Audit snapshot also carries review and excluded records.
    assert overview['total'] == 0
    assert overview['profile_matches'] == 2
    assert overview['fde_count'] == 1
    assert overview['verified'] == 0  # The 95% unknown-availability job stays in review.
    assert overview['needs_review'] == 3
    saved = json.loads((tmp_path / 'public/jobs.json').read_text())
    assert all(isinstance(job['matched_skills'], list) for job in saved['items'])
