from datetime import datetime, timedelta, timezone
import pytest
from db.database import upsert_job, get_job_by_id, enqueue_application_session
from modules.vacancy_contract import readiness, specific_posting_url, verification_status
from modules.posting_verifier import inspect_posting
from factories import verified_job


def test_unknown_cannot_be_promoted_by_a_claimed_status_or_score():
    job = verified_job(job_id='missing-proof')
    job.pop('evidence')
    job.update(availability_status='OPEN',status='READY_TO_APPLY',selection_score=99)
    upsert_job(job)
    saved = get_job_by_id(job['job_id'])
    assert saved['availability_status']=='UNKNOWN'
    assert saved['status']!='READY_TO_APPLY'
    with pytest.raises(ValueError):
        enqueue_application_session(job['job_id'])


def test_ready_contract_requires_current_content_bound_evidence():
    job = verified_job()
    assert readiness(job)['shortlist_ready']
    job['description'] += ' Changed requirements.'
    assert not readiness(job)['shortlist_ready']
    job=verified_job()
    job['evidence']['verification']['expires_at']=(datetime.now(timezone.utc)-timedelta(seconds=1)).isoformat()
    assert not readiness(job)['shortlist_ready']


def test_employer_exclusion_applies_at_persistence_and_approval():
    job=verified_job(job_id='excluded-company',company='Hugging Face')
    upsert_job(job)
    assert get_job_by_id(job['job_id'])['eligibility_status']=='INELIGIBLE'
    with pytest.raises(ValueError):
        enqueue_application_session(job['job_id'])


@pytest.mark.parametrize('url',['https://example.com/careers','https://jobs.ashbyhq.com/company',
    'https://example.com/news/new-jobs','https://example.com/?u=linkedin.com/jobs/view/123'])
def test_directories_and_substring_links_are_not_requisitions(url):
    assert not specific_posting_url(url)


def test_http_ok_and_apply_link_are_not_enough_without_identity():
    result=inspect_posting('<h1>Welcome</h1><a href="/apply">Apply</a>', 'https://example.com/jobs/1', 'AI Engineer','Fixture Small Company')
    assert result['state']=='UNKNOWN'


def test_small_employer_specific_posting_is_supported():
    job=verified_job()
    html=f"<h1>{job['title']}</h1><main>{job['company']} {job['description']}</main><a href='/apply/fixture'>Apply now</a>"
    result=inspect_posting(html,job['job_url'],job['title'],job['company'])
    assert result['state']=='OPEN'
    assert result['application_url']=='https://example.com/apply/fixture'
    assert inspect_posting(html,job['job_url'],'ML Research Scientist',job['company'])['state']=='UNKNOWN'
