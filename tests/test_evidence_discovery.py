import asyncio
import gzip
import json
import httpx
import pytest
from unittest.mock import AsyncMock

from modules import evidence_discovery as discovery


def test_himalayas_uses_public_link_and_ignores_expired_postings():
    source = {'id':'himalayas-ml','kind':'himalayas','name':'Himalayas','url':'https://himalayas.app/jobs/api/search'}
    row = {'title':'AI Engineer','description':'Build machine learning tools','companyName':'Fixture',
           'guid':'guid-123','applicationLink':'https://himalayas.app/companies/fixture/jobs/ai',
           'pubDate':'1700000000','locationRestrictions':['India'],'expiryDate':4070908800}
    jobs = discovery.parse_json_board(source, {'jobs':[row, {**row,'expiryDate':1600000000}]})
    assert len(jobs) == 1
    assert jobs[0]['job_url'] == row['applicationLink']
    assert jobs[0]['company'] == 'Fixture' and jobs[0]['location'] == 'India'
    assert jobs[0]['date_posted'].startswith('2023-')
    assert jobs[0]['evidence']['valid_through'].startswith('2099-')
    assert not jobs[0]['evidence']['official_listing']


def test_arbeitnow_retains_employer_and_ignores_invalid_date():
    source = {'id':'arbeitnow','kind':'arbeitnow','name':'Arbeitnow','url':'https://www.arbeitnow.com/api/job-board-api'}
    row = {'title':'AI Engineer','description':'Build machine learning tools','company_name':'Fixture',
           'url':'https://www.arbeitnow.com/jobs/fixture-ai','created_at':10**50}
    result = discovery.parse_json_board(source, {'data':[row]})[0]
    assert result['company'] == 'Fixture' and result['date_posted'] is None


def test_lever_includes_requirements_lists_and_never_invents_dates():
    source={'id':'startup','name':'Startup','kind':'lever','url':'https://api.lever.co/v0/postings/startup','category':'job'}
    payload=[{'text':'AI Engineer','hostedUrl':'https://jobs.lever.co/startup/1','descriptionPlain':'Build Python AI applications.',
              'lists':[{'text':'Requirements','content':'<p>3+ years of industry experience required.</p>'}],'categories':{'location':'India'}}]
    result=discovery.parse_json_board(source,payload)[0]
    assert '3+ years' in result['description']
    assert result['date_posted'] is None
    assert result['evidence']['official_listing'] is True


def test_greenhouse_updated_time_is_not_a_posting_date():
    source={'id':'company','name':'Company','kind':'greenhouse','url':'https://boards-api.greenhouse.io/v1/boards/company/jobs'}
    jobs=discovery.parse_json_board(source,{'jobs':[{'title':'AI Intern','absolute_url':'https://example.com/jobs/1','content':'Python machine learning.','updated_at':'2026-10-29','location':{'name':'India'}}]})
    assert jobs[0]['date_posted'] is None


def test_jsonld_preserves_remote_country_and_experience():
    source={'id':'company','name':'Company','kind':'careers','url':'https://example.com/careers/ai'}
    body='<script type="application/ld+json">'+json.dumps({'@type':'JobPosting','title':'AI Intern','description':'Python AI work',
            'jobLocationType':'TELECOMMUTE','applicantLocationRequirements':{'name':'India'},
            'experienceRequirements':{'monthsOfExperience':18}})+'</script>'
    jobs=discovery.jsonld_jobs(source,discovery.Page(body))
    assert jobs[0]['location']=='Remote, India'
    assert jobs[0]['experience_range_raw']=='18 months'


def test_contacts_must_appear_in_public_page_and_never_get_invented():
    source={'name':'Small AI Team','url':'https://example.com/careers'}
    body='<a href="mailto:hiring@example.com">Hiring team</a><a href="https://linkedin.com/in/person">Person Name</a>'
    contacts=discovery.public_contacts(source,body,discovery.Page(body))
    assert any(c.get('email')=='hiring@example.com' for c in contacts)
    assert all(c['verification_status']=='PUBLIC_SOURCE' and c['hiring_status']=='UNCONFIRMED' for c in contacts)
    assert discovery.public_contacts(source,'No email published',discovery.Page('No email published'))==[]


def test_conditional_cache_and_source_failure_are_distinct(monkeypatch):
    async def no_dns(url): pass
    monkeypatch.setattr(discovery,'resolve_public_host',no_dns)
    async def run():
        source={'id':'company','name':'Company','kind':'ashby','url':'https://api.ashbyhq.com/posting-api/job-board/company'}
        calls=[]
        def handler(request):
            calls.append(request.headers.get('If-None-Match'))
            return httpx.Response(304) if request.headers.get('If-None-Match') else httpx.Response(200,json={'jobs':[]},headers={'ETag':'version1'})
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            first=await discovery.poll_source(client,source)
            second=await discovery.poll_source(client,source,first)
        assert first['state']=='EMPTY' and second['state']=='UNCHANGED'
        assert calls==[None,'version1']
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda request:httpx.Response(429))) as client:
            failure=await discovery.poll_source(client,source,first)
        assert failure['state']=='ERROR' and failure['failures']==1 and '429' in failure['error']
    asyncio.run(run())


def test_redirect_to_private_address_is_not_fetched(monkeypatch):
    async def no_dns(url): pass
    monkeypatch.setattr(discovery,'resolve_public_host',no_dns)
    async def run():
        calls=[]
        def handler(request):
            calls.append(str(request.url));return httpx.Response(302,headers={'Location':'http://127.0.0.1/secrets'})
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            result=await discovery.poll_source(client,{'id':'x','name':'X','kind':'careers','url':'https://example.com/careers'})
        assert result['state']=='ERROR' and len(calls)==1
    asyncio.run(run())


def test_contact_page_failure_preserves_captured_jobs(monkeypatch):
    async def no_dns(url): pass
    monkeypatch.setattr(discovery,'resolve_public_host',no_dns)
    async def run():
        body='<a href="/team">Our team</a><script type="application/ld+json">'+json.dumps({'@type':'JobPosting','title':'AI Intern','description':'Python AI work'})+'</script>'
        def handler(request):
            return httpx.Response(500) if request.url.path=='/team' else httpx.Response(200,text=body)
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            result=await discovery.poll_source(client,{'id':'x','name':'X','kind':'careers','url':'https://example.com/careers','category':'job'})
        assert result['state']=='PARTIAL'
        assert len(result['jobs'])==1
        assert 'Contact page' in result['error']
    asyncio.run(run())


def test_persisting_jobs_keeps_source_count_numeric(monkeypatch, tmp_path):
    source = {'id': 'fixture-board', 'name': 'Fixture', 'kind': 'ashby',
              'url': 'https://api.ashbyhq.com/posting-api/job-board/fixture', 'category': 'job'}
    job = discovery.job_record(source, 'AI Intern', 'https://example.com/jobs/count',
                               'Build Python AI applications. ' * 12, 'India')
    monkeypatch.setattr(discovery, 'poll_source', AsyncMock(return_value={
        'state': 'WORKS', 'jobs': [job], 'updates': [], 'contacts': []}))
    monkeypatch.setattr('modules.url_validator.batch_validate_jobs', AsyncMock(return_value=[job]))
    captured = []
    monkeypatch.setattr('modules.ingest.ingest_leads', lambda leads: captured.extend(leads))

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(200))) as client:
            return await discovery.run_discovery_cycle(force=True, sources=[source],
                                                       state_path=tmp_path/'sources.json', client=client)

    result = asyncio.run(scenario())
    assert result['status'] == 'success'
    assert result['sources_checked'] == 1
    # The downstream board cycle adds its own count to this result.
    assert result['sources_checked'] + 1 == 2
    assert result['total_scraped'] == 1
    assert {lead.source_url for lead in captured} == {'https://example.com/jobs/count'}


@pytest.mark.parametrize('body,content_type', [
    (b'{"jobs": []}', 'application/json'),
    (b'<html><h1>AI recruitment</h1></html>', 'text/html'),
])
def test_compressed_source_is_decoded_once(monkeypatch, body, content_type):
    async def no_dns(url): pass
    monkeypatch.setattr(discovery, 'resolve_public_host', no_dns)
    compressed = gzip.compress(body)

    def handler(request):
        return httpx.Response(200, headers={'Content-Encoding': 'gzip',
            'Content-Type': content_type, 'Content-Length': str(len(compressed)), 'ETag': 'version-1'},
            stream=httpx.ByteStream(compressed))

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            response = await discovery.get_response(client, 'https://example.com/careers')
        assert response.content == body
        assert 'content-encoding' not in response.headers
        assert response.headers['etag'] == 'version-1'
        assert int(response.headers['content-length']) == len(body)

    asyncio.run(scenario())
