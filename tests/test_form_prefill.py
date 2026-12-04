import asyncio
import json
import os
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI

from db.database import get_job_by_id, upsert_job
from modules.dashboard_api import DashboardStore, create_dashboard_router
from modules.vacancy_contract import requested_form_url
from tests.factories import verified_job


def test_verified_forms_include_open_forms_with_unresolved_preferences():
    from db.database import DB_PATH
    job = verified_job(job_id='prefill-review-fixture')
    del job['evidence']['employer']
    upsert_job(job)
    store = DashboardStore(DB_PATH)
    assert store.jobs(q=job['job_id'], scope='verified_forms')['total'] == 1
    assert store.jobs(q=job['job_id'], scope='shortlist')['total'] == 0
    assert requested_form_url(get_job_by_id(job['job_id'])).endswith('/apply')
    for invalid in (dict(status='APPLIED'), dict(title='Senior AI Engineer'), dict(availability_status='CLOSED')):
        with pytest.raises(ValueError):
            requested_form_url({**job, **invalid})


def test_check_button_refreshes_stale_job_and_explains_block_before_connecting(monkeypatch):
    from modules import form_prefill, url_validator
    from unittest.mock import AsyncMock, Mock
    stale = verified_job(job_id='prefill-stale')
    stale['evidence']['verification']['expires_at'] = '2020-01-01T00:00:00+00:00'
    blocked = verified_job(job_id='prefill-stale', availability_status='BLOCKED')
    blocked['evidence']['verification']['reason'] = 'Employer requires verification.'
    monkeypatch.setattr(form_prefill, 'get_job_by_id', Mock(side_effect=[stale, blocked]))
    audit = AsyncMock()
    monkeypatch.setattr(url_validator, 'audit_and_update_job_availability', audit)
    monkeypatch.setattr(form_prefill,'personal_endpoint',lambda:pytest.fail('A blocked form must not receive candidate data.'))
    with pytest.raises(ValueError, match='Employer requires verification'):
        asyncio.run(form_prefill.check_and_prefill('prefill-stale'))
    audit.assert_awaited_once_with(job_ids=['prefill-stale'], concurrency=1)


def test_personal_job_handoff_resolves_local_url_and_post_dispatches_only_selected_job(monkeypatch):
    from db.database import DB_PATH
    from modules import form_prefill
    from fastapi.testclient import TestClient
    from unittest.mock import AsyncMock
    job = verified_job(job_id='prefill-handoff')
    upsert_job(job)
    submit = AsyncMock(return_value={'message':'Fixture submission'})
    fill = AsyncMock()
    monkeypatch.setattr(form_prefill, 'submit_selected_lever', submit)
    monkeypatch.setattr(form_prefill, 'check_and_prefill', fill)
    app = FastAPI()
    app.include_router(create_dashboard_router(DashboardStore(DB_PATH), personal_prefill=True))
    client = TestClient(app)
    def lookup(source):
        return client.get('/api/dashboard/personal-job', params={'job_id':'different-cloud-id', 'source':source})
    assert lookup(job['job_url']).json()['job_id'] == job['job_id']
    assert lookup('https://example.com/jobs/another').status_code == 404
    assert lookup('http://localhost/').status_code == 400
    submit.assert_not_called()
    assert client.post('/api/dashboard/jobs/prefill-handoff/auto-apply').status_code == 200
    submit.assert_awaited_once_with(job['job_id'])
    fill.assert_not_called()


@pytest.mark.skipif(os.getenv('AAROH_BROWSER_FIXTURE') != '1', reason='Requires isolated local Chromium')
def test_dashboard_button_fills_known_ashby_fields_and_preserves_unknown_questions(tmp_path, monkeypatch):
    from playwright.async_api import async_playwright
    from modules import candidate, form_prefill
    from db.database import DB_PATH
    root = Path(__file__).resolve().parents[1]
    job = verified_job(job_id='prefill-browser-fixture', job_url='https://jobs.ashbyhq.com/fixture/12345678')
    application = job['job_url'] + '/application'
    job['evidence']['verification']['application_url'] = application
    del job['evidence']['employer']
    resume = tmp_path / 'fixture.pdf'
    from pypdf import PdfWriter
    pdf = PdfWriter()
    pdf.add_blank_page(width=300, height=400)
    pdf.add_metadata({'/Subject':'Synthetic test document. ' * 650})
    pdf.write(str(resume))
    profile = tmp_path / 'profile.json'
    profile.write_text(json.dumps({'core_skills':['Python'], 'education':{}, 'career_preferences':{'years_of_experience':1},
        'personal_info':{'full_name':'Fixture Applicant','email':'fixture@example.test'},
        'application_answers':{'Current company':'Not currently employed'}, 'documents':{'resume_path':str(resume)}}))
    monkeypatch.setattr(candidate, 'PROFILE_PATH', profile)
    upsert_job(job)
    api = FastAPI()
    api.include_router(create_dashboard_router(DashboardStore(DB_PATH, profile), personal_prefill=True))
    html = '''<div class="ashby-application-form-container"><label>Full Name<input></label>
        <label>Can you work onsite?<input required></label><label>Email Address<input type=email></label>
        <label>Current company<input></label><label>Upload your current CV<input type=file></label>
        <button onclick="window.sent=true">Submit Application</button></div>'''

    async def scenario():
        async with async_playwright() as pw, httpx.AsyncClient(transport=httpx.ASGITransport(app=api),base_url='http://127.0.0.1') as client:
            directory = tmp_path / 'fixture-browser'
            context = await pw.chromium.launch_persistent_context(str(directory), headless=True,
                args=['--remote-debugging-port=0','--host-resolver-rules=MAP jobs.ashbyhq.com ~NOTFOUND'])
            try:
                port, path = (directory / 'DevToolsActivePort').read_text().splitlines()[:2]
                monkeypatch.setattr(form_prefill,'personal_endpoint',lambda:f'ws://127.0.0.1:{port}{path}')
                dashboard = await context.new_page()
                await context.route('**/*', lambda route: route.fulfill(body=html,content_type='text/html') if route.request.url==application else route.abort())
                async def local(route):
                    from urllib.parse import urlsplit
                    target = urlsplit(route.request.url)
                    if target.hostname != '127.0.0.1':
                        return await route.abort()
                    if target.path == '/':
                        return await route.fulfill(path=root/'templates/index.html')
                    if target.path.startswith('/static/') and target.path.split('/')[-1] in {'workspace.js','workspace.css'}:
                        return await route.fulfill(path=root/target.path[1:])
                    response = await client.request(route.request.method, target.path+('?' + target.query if target.query else ''))
                    await route.fulfill(status=response.status_code,content_type='application/json',body=response.content)
                await dashboard.route('**/*',local)
                from urllib.parse import urlencode
                await dashboard.goto('http://127.0.0.1/#' + urlencode({'job':'vm-fixture','source':job['job_url']}))
                await dashboard.get_by_role('dialog').wait_for()
                assert await dashboard.locator('#detail-title').inner_text() == job['title']
                await dashboard.keyboard.press('Escape')
                await dashboard.locator('[data-scope=verified_forms]').click()
                await dashboard.locator('#search').fill('prefill-browser-fixture')
                button=dashboard.locator('article button[data-prefill=prefill-browser-fixture]')
                await button.wait_for()
                for width in (1440, 390):
                    await dashboard.set_viewport_size({'width':width, 'height':900})
                    card = dashboard.locator('article').filter(has_text=job['title']).filter(has=dashboard.locator('button[data-prefill=prefill-browser-fixture]'))
                    link = card.get_by_role('link', name='Apply on site')
                    assert await link.get_attribute('href') == application
                    for control in (link, button):
                        box = await control.bounding_box()
                        assert box['width'] >= 64 and box['height'] >= 48 and box['x'] + box['width'] <= width
                await button.click()
                await dashboard.wait_for_function("""() => {
                    const msg=document.querySelector('[data-fill-message="prefill-browser-fixture"]')?.textContent;
                    return msg && !msg.startsWith('Checking');
                }""", timeout=45000)
                assert 'Filled 4 fields.' in await dashboard.locator('[data-fill-message=prefill-browser-fixture]').first.inner_text()
                employer = next(p for p in context.pages if p.url == application)
                assert await employer.get_by_label('Full Name').input_value() == 'Fixture Applicant'
                assert await employer.get_by_label('Email Address').input_value() == 'fixture@example.test'
                assert await employer.get_by_label('Current company').input_value() == 'Not currently employed'
                assert not await employer.get_by_label('Can you work onsite?').input_value()
                assert await employer.locator('input[type=file]').evaluate('el=>el.files[0].name') == 'fixture.pdf'
                assert not await employer.evaluate('window.sent === true')
                assert get_job_by_id(job['job_id'])['application_status'] == 'NEEDS_INPUT'
            finally:
                await context.close()
    asyncio.run(scenario())
