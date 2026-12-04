import asyncio
import os

import pytest

from factories import verified_job
from modules import lever_application as lever


URL = 'https://jobs.lever.co/fixture/ac8be881-6d70-4c19-820d-5c76571797ba'


def test_exact_route_and_preferences():
    job = verified_job(job_url=URL, title='Junior AI Engineer', location='Bengaluru, India')
    profile = {'career_preferences': {'target_roles': ['AI Engineer'], 'preferred_locations': ['Bengaluru']}}
    assert lever.target_form(job) == URL + '/apply'
    assert lever.matches_preferences(job, profile)
    assert not lever.matches_preferences({**job, 'title': 'Recruiter'}, profile)
    assert not lever.matches_preferences({**job, 'location': 'Berlin'}, profile)
    assert lever.matches_preferences({**job, 'title': 'Engineering Intern – Gen AI'},
        {'career_preferences': {'target_roles': ['AI Intern'], 'preferred_locations': ['India']}})
    job['evidence']['verification']['application_url'] = URL.replace('fixture/', 'unrelated/')
    assert lever.target_form(job) is None


def test_recheck_can_promote_previously_unassessed_job(monkeypatch):
    from db.database import upsert_job, SessionLocal, JobPosting
    from modules.candidate import load_candidate_profile
    job = verified_job(job_id='recently-rechecked', job_url=URL.replace('ac8be881', 'ac8be882'))
    upsert_job(job)
    with SessionLocal() as db:
        db.query(JobPosting).filter_by(job_id=job['job_id']).update({'eligibility_status': 'NEEDS_REVIEW'})
        db.commit()
    profile = load_candidate_profile()
    profile['career_preferences'] = {'target_roles': ['AI Engineer'], 'preferred_locations': ['India']}
    monkeypatch.setattr(lever, 'load_candidate_profile', lambda: profile)
    assert [j['job_id'] for j in lever.eligible_candidates(job['job_id'])] == [job['job_id']]


def test_personal_chrome_uses_only_its_advertised_endpoint(tmp_path, monkeypatch):
    from modules.personal_chrome import personal_endpoint
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path))
    port_file = tmp_path / 'Google/Chrome/User Data/DevToolsActivePort'
    port_file.parent.mkdir(parents=True)
    assert personal_endpoint() is None
    for content in ('9222', '70000\n/devtools/browser/abc', '4321\n//other.example/path',
                    '9222\n/devtools/browser/name?redirect=x'):
        port_file.write_text(content)
        assert personal_endpoint() is None
    port_file.write_bytes(b'12450\r\n/devtools/browser/abc-def\r\n')
    assert personal_endpoint() == 'ws://127.0.0.1:12450/devtools/browser/abc-def'


def test_crash_after_reservation_cannot_replay(monkeypatch):
    from db.database import enqueue_application_session, upsert_job, get_job_by_id
    job = verified_job(job_id='auto-lever-reservation', job_url=URL)
    upsert_job(job)
    session = enqueue_application_session(job['job_id'], automatic_url=URL+'/apply', worker_id='worker')
    args = session['session_id'], 'worker', URL+'/apply'
    with pytest.raises(ValueError):
        lever.check_session(*args, reserve=True)
    monkeypatch.setenv('DRY_RUN', 'false')
    lever.check_session(*args, reserve=True)
    with pytest.raises(ValueError):
        lever.check_session(*args, reserve=True)
    with pytest.raises(ValueError):
        enqueue_application_session(job['job_id'])
    assert get_job_by_id(job['job_id'])['application_status'] == 'SUBMISSION_UNCONFIRMED'


@pytest.mark.skipif(os.getenv('AAROH_BROWSER_FIXTURE') != '1', reason='Requires a local Playwright Chromium installation')
def test_browser_submission_and_verification_handoff(tmp_path):
    from playwright.async_api import async_playwright
    from modules.candidate import load_candidate_profile
    html = """<form id="application-form" method="POST"><input name="name" required>
      <input type="email" name="email" required><input type="file" name="resume">
      <button id="btn-submit" data-qa="btn-submit" type="button"
        onclick="document.body.textContent='Thank you for applying!'">Submit application</button></form>"""

    async def scenario():
        async with async_playwright() as pw:
            browser = await pw.chromium.launch()
            context = await browser.new_context(service_workers='block')
            # Intercept every request; no personal information leaves Chromium.
            content = html
            await context.route('**/*', lambda route: route.fulfill(content_type='text/html', body=content))
            page = await context.new_page()
            states = []
            status, evidence = await lever.apply_standard_form(page, URL+'/apply', load_candidate_profile(), states.append)
            assert status == 'CONFIRMED_SUBMITTED' and evidence['receipt_text'] == 'Thank you for applying!'
            assert states == [False, False, True]
            states.clear()
            content = html + '<p>Verify you are human</p>'
            await page.goto('about:blank')
            status, _ = await lever.apply_standard_form(page, URL+'/apply', {}, states.append)
            assert status == 'NEEDS_LOGIN' and not states
            content = html.replace('<button', '<input name="work_permit" required><button')
            await page.goto('about:blank')
            with pytest.raises(ValueError, match='employer question'):
                await lever.apply_standard_form(page, URL+'/apply', load_candidate_profile(), states.append)
            assert True not in states
            await browser.close()
    asyncio.run(scenario())
