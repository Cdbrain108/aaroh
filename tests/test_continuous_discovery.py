import asyncio
import json
import sqlite3
from datetime import datetime, timedelta, timezone
from types import ModuleType
from unittest.mock import AsyncMock

import httpx
import pytest

from modules import announcement_discovery as announcements
from modules import evidence_discovery as discovery
from modules import walkin_scout as walkins
from modules.discovery_settings import DiscoverySettings
from tests.factories import verified_job


def test_telegram_keeps_post_identity_caption_links_and_actual_time():
    html = '''<div data-post="Jobs204/101"><div class="tgme_widget_message_text">Company: Fixture Small Company<br>Role: Junior AI Engineer<br>Fresh graduates welcome. Hiring Python developers.<a href="https://example.com/jobs/101">Apply</a></div><time datetime="2026-11-22T09:00:00+00:00"></time></div>
    <div data-post="Jobs204/102"><div class="tgme_widget_message_text">Role: AI Intern<br>Hiring Python interns.</div></div>'''
    posts = announcements.TelegramPosts(html).posts
    assert len(posts) == 2
    assert posts[0]['url'] == 'https://t.me/Jobs204/101'
    assert posts[0]['published_at'] == '2026-11-22T09:00:00+00:00'
    assert posts[1]['published_at'] is None
    jobs, updates, events = announcements.records_from_posts({'id': 'telegram-test', 'name': '@Test', 'kind': 'telegram'}, posts)
    assert len(jobs) == 1 and len(updates) == 2 and events == []
    assert jobs[0]['company'] == 'Fixture Small Company'
    assert jobs[0]['date_posted'] is None
    assert jobs[0]['description_source'] == 'snippet'
    assert jobs[0]['evidence']['source_url'] == posts[0]['url']


def test_atom_and_rss_do_not_use_revision_as_publication():
    atom = '''<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>AI hiring</title><link href="https://youtube.com/watch?v=fixture"/><updated>2026-11-22T00:00:00Z</updated><content>Python walk-in recruitment.</content></entry></feed>'''
    assert announcements.parse_feed(atom)[0]['published_at'] is None
    rss = '''<rss><channel><item><title>AI hiring</title><link>https://example.com/news/notice</link><pubDate>Sun, 22 Nov 2026 10:00:00 GMT</pubDate><description>Hiring AI interns.</description></item></channel></rss>'''
    assert announcements.parse_feed(rss)[0]['published_at'] == '2026-11-22T10:00:00+00:00'


def test_instagram_without_connection_is_explicit(monkeypatch):
    monkeypatch.delenv('INSTAGRAM_ACCESS_TOKEN', raising=False)
    result = asyncio.run(announcements.poll_announcements(None, {'kind': 'instagram_api', 'url': 'https://graph.instagram.com/123/media'}))
    assert result['state'] == 'NOT_CONFIGURED'
    assert result['jobs'] == []
    with pytest.raises(ValueError, match='caption'):
        announcements.parse_announcement('<meta property="og:description" content="Log in to Instagram">', 'https://www.instagram.com/p/fixture/')


def test_web_search_rotates_roles_locations_and_all_contexts(monkeypatch):
    import sys
    calls = []
    class Engine:
        def __init__(self, **kwargs): pass
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def text(self, query, **kwargs):
            calls.append((query, kwargs))
            return [{'title': 'Junior AI Engineer hiring', 'href': 'https://example.com/jobs/new', 'body': 'Fresh graduates wanted for Python AI.'}]
    module = ModuleType('ddgs'); module.DDGS = Engine
    monkeypatch.setitem(sys.modules, 'ddgs', module)
    monkeypatch.setattr('modules.candidate.load_candidate_profile', lambda: {'career_preferences': {
        'target_roles': ['AI Engineer', 'LLM Engineer', 'AI Intern', 'Agentic AI Developer', 'Python AI Developer'],
        'preferred_locations': ['Hyderabad', 'Pune']}})
    monkeypatch.setattr('modules.discovery_settings.load_discovery_settings', lambda: DiscoverySettings(search_queries_per_cycle=5))
    async def run():
        first, state = await announcements.search_posts({}, {})
        second, next_state = await announcements.search_posts({}, state)
        assert first and second
        assert state['query_offset'] != next_state['query_offset']
    asyncio.run(run())
    assert any('instagram.com' in query for query, _ in calls[:5])
    assert any('youtube.com' in query for query, _ in calls[:5])
    assert all(kwargs['timelimit'] == 'w' for _, kwargs in calls)


def test_preferred_locations_and_portals_receive_fair_board_queries():
    from modules.board_discovery import board_queries
    queries = board_queries(['AI Engineer', 'LLM Engineer', 'AI Intern'], ['Pune', 'Singapore'], ['linkedin', 'naukri'])
    assert {q[0] for q in queries[:3]} == {'AI Engineer', 'LLM Engineer', 'AI Intern'}
    assert {q[-1] for q in queries[:3]} == {'linkedin', 'naukri'}
    assert {q[1] for q in queries} == {'Pune, India', 'Singapore'}
    assert len(queries) == 12


def test_social_walkin_never_gets_confirmed_and_changed_date_updates_same_event(tmp_path):
    first_dt = datetime.now(timezone.utc) + timedelta(days=2)
    second_dt = datetime.now(timezone.utc) + timedelta(days=3)
    text = f'''Company: Fixture Small Company
Role: Junior AI Engineer Walk-in
Location: Hyderabad, India
Date: {first_dt.strftime('%d %B %Y')}
Time: 10:00 AM
Venue: Example Office, Hyderabad
Fresh graduates welcome. Build Python and SQL AI applications. '''+'Document and evaluate AI systems. '*8
    event = walkins.event_from_announcement(text, 'https://t.me/Jobs204/103', 'Telegram')
    assert event['starts_at'].startswith(first_dt.strftime('%Y-%m-%dT10:00'))
    path = str(tmp_path/'events.sqlite')
    walkins.upsert_walkin_events([event], path)
    assert walkins.get_all_walkin_drives(db_path=path)[0]['verified_status'] == 'NEEDS_REVIEW'
    updated = {**event, 'starts_at': second_dt.strftime('%Y-%m-%dT10:00:00+05:30'), 'ends_at': second_dt.strftime('%Y-%m-%dT13:00:00+05:30')}
    walkins.upsert_walkin_events([updated], path)
    records = walkins.get_all_walkin_drives(db_path=path)
    assert len(records) == 1 and records[0]['starts_at'] == updated['starts_at']
    assert walkins.get_all_walkin_drives(verified_only=True, db_path=path) == []


def test_event_verification_expires_and_cancelled_event_is_hidden(tmp_path):
    from modules.evidence_discovery import Page
    source = {'name': 'Fixture Small Company', 'url': 'https://example.com/careers/drive', 'kind': 'careers'}
    start = datetime.now(timezone.utc)+timedelta(days=2)
    event = {'@type': 'Event', 'name': 'Junior AI Engineer Walk-in', 'description': 'Fresh graduates welcome. Build Python and SQL AI applications. '*8,
        'url': source['url'], 'startDate': start.isoformat(), 'endDate': (start+timedelta(hours=3)).isoformat(),
        'organizer': {'name': source['name']}, 'location': {'address': {'streetAddress': 'Fixture Office', 'addressLocality': 'Hyderabad', 'addressCountry': 'India'}}}
    captured = walkins.structured_events(source, Page('<script type="application/ld+json">'+json.dumps(event)+'</script>'))[0]
    path = str(tmp_path/'events.sqlite'); walkins.upsert_walkin_events([captured], path)
    item = walkins.get_all_walkin_drives(db_path=path)[0]
    assert item['verified_status'] == 'VERIFIED_ACTIVE'
    assert walkins.classify_event(item, datetime.now(timezone.utc)+timedelta(hours=7))[0] == 'NEEDS_REVIEW'
    captured['evidence']['cancelled'] = True; walkins.upsert_walkin_events([captured], path)
    assert walkins.get_all_walkin_drives(db_path=path) == []


def test_old_walkin_seeds_are_retired_without_deletion(tmp_path):
    path = str(tmp_path/'events.sqlite'); walkins.init_walkin_table(path)
    with sqlite3.connect(path) as db:
        db.execute("INSERT INTO walkin_drives (drive_id,company,role_title,drive_dates,reporting_time,venue_address,city,verified_status) VALUES ('walkin_fake_2024_01','Fake','AI Engineer','Every Friday','10AM','Invented','Hyderabad','VERIFIED_ACTIVE')")
    assert walkins.seed_walkin_drives(path) == 0
    assert walkins.get_all_walkin_drives(db_path=path) == []
    with sqlite3.connect(path) as db: assert db.execute('SELECT verified_status FROM walkin_drives').fetchone()[0] == 'RETIRED_SEED'


def test_distinct_requisitions_do_not_merge_or_lose_application_decisions():
    from db.database import upsert_job, get_job_by_id
    from modules.vacancy_identity import unique_vacancies
    one = verified_job(job_id='distinct-1'); two = verified_job(job_id='distinct-2')
    upsert_job(one); upsert_job(two)
    assert get_job_by_id(one['job_id']) and get_job_by_id(two['job_id'])
    assert len(unique_vacancies([one, two])) == 2


def test_worker_health_is_online_only_with_recent_heartbeat(monkeypatch, tmp_path):
    from modules import worker_health
    monkeypatch.setattr(worker_health, 'HEALTH_PATH', tmp_path/'heartbeat.json')
    worker_health.save_health()
    assert worker_health.health_projection()['status'] == 'online'
    assert worker_health.health_projection(datetime.now(timezone.utc)+timedelta(minutes=2))['status'] == 'offline'
    worker_health.save_health('stopped')
    assert worker_health.health_projection()['status'] == 'offline'


def test_completed_snapshot_publishes_without_new_job_ids(monkeypatch, tmp_path):
    from modules import scout_service as service
    import modules.dashboard_export as export
    monkeypatch.setattr(service, 'STATE_PATH', tmp_path/'runtime.json')
    monkeypatch.setattr('modules.job_scout.run_live_scout_and_score', AsyncMock(return_value={'status': 'success', 'total_scraped': 0}))
    monkeypatch.setattr(service, 'ledger_versions', lambda: {})
    monkeypatch.setattr(export, 'sync_jobs', lambda: ([], {'verified': 0}))
    events = []
    monkeypatch.setattr(export, 'sync_runtime', lambda state: events.append(('snapshot', dict(state))))
    async def publish(**kwargs):
        assert events[-1][1]['status'] == 'success'
        assert events[-1][1]['completed_at'] and events[-1][1]['next_run_at']
        events.append(('published', None)); return {'status': 'published'}
    monkeypatch.setattr('modules.snapshot_publication.publish_snapshot', publish)
    result = asyncio.run(service.run_cycle())
    assert result['new_records'] == 0
    assert result['publication']['status'] == 'published'
    assert any(name == 'published' for name, _ in events)


def test_nonempty_discovery_runs_real_ledger_scoring(monkeypatch):
    from modules.job_scout import _run_live_scout_and_score
    report = {'status': 'success', 'total_scraped': 1, 'sources_checked': 1}
    monkeypatch.setattr('modules.evidence_discovery.run_discovery_cycle', AsyncMock(return_value=report))
    monkeypatch.setattr('modules.board_discovery.poll_boards', AsyncMock(return_value={}))
    result = asyncio.run(_run_live_scout_and_score())
    assert result['sources_checked'] == 1 and result['high_odds_matches'] >= 0


def test_due_rechecks_persist_a_closed_job_and_preserve_a_sticky_status(monkeypatch):
    from db.database import upsert_job, SessionLocal, JobPosting, get_job_by_id
    from modules.url_validator import audit_and_update_job_availability
    job = verified_job(job_id='recheck-sticky', status='APPLIED_SUCCESSFULLY'); upsert_job(job)
    with SessionLocal() as db:
        db.query(JobPosting).filter_by(job_id=job['job_id']).update({'availability_checked_at': datetime.now(timezone.utc).replace(tzinfo=None)-timedelta(days=2)})
        db.commit()
    async def validate(jobs, **kwargs):
        return [{**j, 'availability_status': 'CLOSED', 'url_health': {'availability_state': 'CLOSED', 'reason': 'Employer closed the role.'}} for j in jobs]
    monkeypatch.setattr('modules.url_validator.batch_validate_jobs', validate)
    asyncio.run(audit_and_update_job_availability(limit=200, due_only=True))
    saved = get_job_by_id(job['job_id'])
    assert saved['availability_status'] == 'CLOSED'
    assert saved['status'] == 'APPLIED_SUCCESSFULLY'


def test_recheck_merges_concurrent_metadata_and_discards_changed_posting(monkeypatch):
    from db.database import JobPosting, SessionLocal, get_job_by_id, upsert_job
    from modules.job_serialization import json_object
    from modules.url_validator import audit_and_update_job_availability
    for jid in ('concurrent-metadata', 'concurrent-rewrite', 'concurrent-verifier'):
        upsert_job(verified_job(job_id=jid))

    async def validate(jobs, **kwargs):
        results = []
        for job in jobs:
            jid = job['job_id']
            if not jid.startswith('concurrent-'):
                continue
            with SessionLocal() as db:
                row = db.query(JobPosting).filter_by(job_id=jid).one()
                evidence = json_object(row.evidence)
                if jid == 'concurrent-rewrite':
                    row.title = 'Different vacancy'
                elif jid == 'concurrent-verifier':
                    evidence['verification']['reason'] = 'A more recent inspection'
                else:
                    row.decision_status = 'APPLIED'
                    evidence['source_note'] = 'Metadata saved during the check'
                row.evidence = json.dumps(evidence)
                db.commit()
            checked_evidence = dict(json_object(job['evidence']))
            checked_evidence['verification'] = {**checked_evidence['verification'], 'state': 'CLOSED'}
            results.append({**job, 'evidence': checked_evidence, 'url_health': {'availability_state': 'CLOSED'}})
        return results

    monkeypatch.setattr('modules.url_validator.batch_validate_jobs', validate)
    report = asyncio.run(audit_and_update_job_availability())
    assert (report['saved'], report['superseded']) == (1, 2)
    saved = get_job_by_id('concurrent-metadata')
    assert saved['availability_status'] == 'CLOSED' and saved['decision_status'] == 'APPLIED'
    assert json_object(saved['evidence'])['source_note'] == 'Metadata saved during the check'
    assert get_job_by_id('concurrent-rewrite')['availability_status'] == 'OPEN'
    assert json_object(get_job_by_id('concurrent-verifier')['evidence'])['verification']['reason'] == 'A more recent inspection'


def test_rediscovery_preserves_newer_check_and_sourced_employer():
    from db.database import get_job_by_id, upsert_job
    from modules.job_serialization import json_object
    job = verified_job(job_id='stale-verification-copy')
    upsert_job(job)
    check = job['evidence']['verification']
    older = {**check, 'state': 'UNKNOWN', 'checked_at': (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()}
    upsert_job({**job, 'evidence': {'employer': {}, 'verification': older}})
    saved = get_job_by_id(job['job_id'])
    assert saved['availability_status'] == 'OPEN'
    assert json_object(saved['evidence'])['employer'] == job['evidence']['employer']
    assert json_object(saved['evidence'])['verification'] == check


def test_announced_job_is_hydrated_from_employer_page_and_ingested(monkeypatch, tmp_path):
    from db.database import SessionLocal, JobPosting
    source = {'id': 'telegram-integration', 'name': '@Fixture', 'kind': 'telegram', 'category': 'job', 'url': 'https://t.me/s/Fixture'}
    url = 'https://example.com/jobs/announced-integration'
    caption = f'<div data-post="Fixture/42"><div class="tgme_widget_message_text">Company: Fixture Small Company<br>Role: Junior AI Engineer<br>Hiring fresh graduates for Python AI.<a href="{url}">Apply</a></div><time datetime="2026-11-22T10:00:00Z"></time></div>'
    employer = '<script type="application/ld+json">'+json.dumps({'@type': 'JobPosting', 'title': 'Junior AI Engineer',
        'description': 'Fresh graduates welcome. Build AI applications with Python and SQL. '*8,
        'hiringOrganization': {'name': 'Fixture Small Company'}, 'url': url,
        'datePosted': '2026-11-21', 'jobLocation': {'address': {'addressLocality': 'Hyderabad', 'addressCountry': 'India'}}})+'</script><input type="email" name="email"><input type="file" name="resume">'
    async def no_dns(url): pass
    monkeypatch.setattr(discovery, 'resolve_public_host', no_dns)
    original_client = httpx.AsyncClient
    def handler(request): return httpx.Response(200, text=caption if request.url.host == 't.me' else employer)
    transport = httpx.MockTransport(handler)
    def client_factory(*args, **kwargs):
        kwargs.setdefault('transport', transport); return original_client(*args, **kwargs)
    monkeypatch.setattr('modules.url_validator.httpx.AsyncClient', client_factory)
    async def scenario():
        async with original_client(transport=transport) as client:
            return await discovery.run_discovery_cycle(force=True, sources=[source], state_path=tmp_path/'sources.json', client=client)
    result = asyncio.run(scenario())
    assert result['total_scraped'] == 1 and result['source_errors'] == 0
    with SessionLocal() as db:
        job = db.query(JobPosting).filter_by(job_url=url).one()
        assert 'Fresh graduates welcome' in job.description
        assert job.description_source == 'page_fetch'
        assert job.posted_at.date().isoformat() == '2026-11-21'
        assert json.loads(job.evidence)['source_url'] == 'https://t.me/Fixture/42'
        assert json.loads(job.evidence)['verification']['application_route_verified'] is True


def test_fixed_fetcher_retries_legacy_errors_instead_of_old_backoff(monkeypatch, tmp_path):
    now = datetime.now(timezone.utc).isoformat()
    path = tmp_path/'sources.json'
    path.write_text(json.dumps({'sources': {'x': {'checked_at': now, 'failures': 30, 'state': 'ERROR'}}}))
    poll = AsyncMock(return_value={'state': 'EMPTY', 'checked_at': now, 'jobs': [], 'updates': [], 'fetcher_version': discovery.FETCHER_VERSION})
    monkeypatch.setattr(discovery, 'poll_source', poll)
    source = {'id': 'x', 'name': 'Fixture', 'kind': 'careers', 'url': 'https://example.com/careers'}
    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(200))) as client:
            return await discovery.run_discovery_cycle(sources=[source], state_path=path, persist_jobs=False, client=client)
    assert asyncio.run(scenario())['sources_checked'] == 1
    assert poll.await_count == 1


def test_completed_source_is_saved_when_another_source_times_out(monkeypatch, tmp_path):
    async def poll(client, source, previous):
        if source['id'] == 'slow': await asyncio.Event().wait()
        return {'state': 'EMPTY', 'checked_at': datetime.now(timezone.utc).isoformat(), 'jobs': [], 'updates': []}
    monkeypatch.setattr(discovery, 'poll_source', poll)
    sources = [{'id': key, 'name': key, 'kind': 'careers', 'url': 'https://example.com/'+key} for key in ('fast', 'slow')]
    path = tmp_path/'sources.json'
    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(200))) as client:
            with pytest.raises(TimeoutError):
                await asyncio.wait_for(discovery.run_discovery_cycle(force=True, sources=sources, state_path=path,
                                                                    persist_jobs=False, client=client), timeout=.05)
    asyncio.run(scenario())
    assert json.loads(path.read_text())['sources']['fast']['state'] == 'EMPTY'
