import asyncio
import json
import os
from unittest.mock import AsyncMock

import httpx
import pytest

from modules.employer_jd import EmployerReader, employer_posting_url, published_fields, source_quotes
from modules.dashboard_api import DashboardStore
from tests.factories import verified_job


def test_directory_counts_only_matching_open_or_reviewable_entry_jobs():
    from db.database import DB_PATH, upsert_job
    for jid, company, title, desc in (
        ('directory-ai', 'Mixed Directory Employer', 'AI Intern', 'Fresh graduates welcome.'),
        ('directory-senior', 'Mixed Directory Employer', 'Senior AI Engineer', 'Minimum 4 years of experience.'),
        ('directory-sales', 'Sales Directory Employer', 'AI PreSales Intern', 'Fresh graduates welcome.'),
        ('directory-unknown', 'Unknown Directory Employer', 'AI Engineer', 'Collaborate with our team.'),
    ):
        upsert_job(verified_job(job_id=jid, company=company, title=title,
                                description=('Develop machine learning pipelines in Python. ' * 6) + desc))
    orgs = {i['name']: i for i in DashboardStore(DB_PATH).organizations()['items']}
    assert orgs['Mixed Directory Employer']['record_count'] == 1
    assert orgs['Mixed Directory Employer']['postings'] == [{'job_id': 'directory-ai', 'title': 'AI Intern'}]
    assert 'Sales Directory Employer' not in orgs and 'Unknown Directory Employer' not in orgs


def test_choose_employer_link_and_validate_model_passage_ids(monkeypatch):
    url = 'https://jobs.ashbyhq.com/acme/abcd1234'
    job = {'job_url': 'https://example.com/jobs/123', 'evidence': {'employer_posting_url': url + '/application'}}
    assert employer_posting_url(job) == url
    assert employer_posting_url({**job, 'evidence': {'employer_posting_url': 'https://unrelated.example/jobs/1'}}) is None
    query = AsyncMock(return_value='{"experience":2, "responsibility":1, "qualification":-1, "company":true}')
    monkeypatch.setattr('modules.selection_scorer.query_multi_provider_llm', query)
    text = 'Build AI systems with Python.\nFresh graduates are welcome.'
    assert asyncio.run(source_quotes(text)) == {'responsibility': 'Build AI systems with Python.', 'experience': 'Fresh graduates are welcome.'}
    assert query.await_args.kwargs['configured_first']
    assert published_fields({'employmentType':['INTERN'], 'jobLocation':{'address':{'addressLocality':'Pune','addressCountry':{'name':'India'}}}}) == {'employment_type':'INTERN','locations':'Pune, India'}


@pytest.mark.skipif(os.getenv('AAROH_BROWSER_FIXTURE') != '1', reason='Requires local Chromium')
def test_reads_client_rendered_full_description_without_external_navigation():
    from playwright.async_api import async_playwright
    url = 'https://jobs.lever.co/fixture/abcd1234'
    body = 'Fresh graduates build machine learning pipelines in Python. ' * 70
    html = f"""<html><body><script>setTimeout(()=>{{document.body.innerHTML =
        '<h1>AI Intern</h1><span>Fixture Company</span><main><p>{body}</p><form>Private form</form></main>'
    }},100)</script></body></html>"""
    async def scenario():
        async with async_playwright() as pw, httpx.AsyncClient(transport=httpx.MockTransport(lambda req: httpx.Response(404))) as client:
            browser = await pw.chromium.launch()
            try:
                result = await EmployerReader(browser).read(html, url, 'AI Intern', 'Fixture Company', client)
                assert result and result[1].strip() == body.strip()
                assert not await EmployerReader(browser).read(html, url, 'Different job', 'Fixture Company', client)
            finally:
                await browser.close()
    asyncio.run(scenario())


@pytest.mark.skipif(os.getenv('AAROH_BROWSER_FIXTURE') != '1', reason='Requires local Chromium')
def test_long_structured_teaser_expands_to_the_rendered_requirements():
    from playwright.async_api import async_playwright
    from modules.opportunity_policy import experience_evidence
    url = 'https://jobs.lever.co/fixture/abcd1234'
    teaser = 'Develop machine learning models with the infrastructure team. ' * 5
    posting = {'@type':'JobPosting', 'title':'AI Engineer', 'description':teaser.strip() + '…',
               'hiringOrganization':{'name':'Fixture Company'}}
    html = f'''<script type="application/ld+json">{json.dumps(posting)}</script>
        <h1>AI Engineer</h1><main><div id="job-description"><p>{teaser}</p></div>
        <aside>Other roles require ten years of experience.</aside></main>
        <script>setTimeout(() => document.querySelector('#job-description').insertAdjacentHTML('beforeend',
          '<h2>Responsibilities</h2><p>Train and evaluate the production models.</p><h2>Qualifications</h2><p>Minimum 4 years of experience required.</p>'), 500)</script>'''
    async def scenario():
        async with async_playwright() as pw, httpx.AsyncClient(transport=httpx.MockTransport(lambda req: httpx.Response(404))) as client:
            browser = await pw.chromium.launch()
            try:
                read = EmployerReader(browser).read
                result = await read(html, url, 'AI Engineer', 'Fixture Company', client)
                assert result and 'Train and evaluate' in result[1] and 'Other roles' not in result[1]
                required, _ = experience_evidence({'description': result[1]})
                assert max(item['minimum'] for item in required) == 4
                unrelated = html.replace('<p>' + teaser + '</p>', '<p>' + 'Unrelated role. ' * 50 + '</p>')
                assert (await read(unrelated, url, 'AI Engineer', 'Fixture Company', client))[1] == posting['description']
                assert not await read(html, url, 'AI Engineer', 'Other Company', client)
            finally:
                await browser.close()
    asyncio.run(scenario())


def test_rediscovery_and_http_recheck_keep_the_captured_jd_when_the_known_teaser_returns(monkeypatch):
    from db.database import upsert_job
    from modules.url_validator import batch_validate_jobs
    from modules.vacancy_contract import content_digest
    teaser = 'Build and evaluate machine learning models in Python. ' * 5
    full = teaser + '\nMinimum 4 years of experience required.'
    job = verified_job(job_id='dom-preview-refresh', description=full)
    job['evidence']['employer_jd'] = {'content_hash': content_digest(full), 'preview_hash': content_digest(teaser)}
    upsert_job(job)
    incoming = {k: job[k] for k in ('job_id','title','company','job_url')}
    row = upsert_job({**incoming, 'description': teaser, 'description_source':'jobspy'})
    assert row.description == full
    health = {'availability_state':'OPEN', 'identity_verified':True, 'description':teaser,
              'application_url':job['job_url'], 'application_route_verified':True, 'reason':'Checked',
              'url':job['job_url'], 'title':job['title'], 'company':job['company'], 'is_active':True}
    monkeypatch.setattr('modules.url_validator.check_url_health', AsyncMock(return_value=health))
    checked, = asyncio.run(batch_validate_jobs([job]))
    assert checked['description'] == full and checked['evidence']['verification']['content_hash'] == content_digest(teaser)
    changed = teaser.replace('Python', 'C++') + '\nFreshers welcome.'
    assert upsert_job({**incoming, 'description':changed}).description == changed
