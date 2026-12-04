"""Submit the standard single-page Lever form from the local candidate session."""
import asyncio
from contextlib import asynccontextmanager
from datetime import datetime
import json
import os
import re
from urllib.parse import urlsplit

from modules.application_approval import approval_matches
from modules.candidate import load_candidate_profile, resume_metadata
from modules.job_serialization import json_object
from modules.staging_checks import observed_receipt, verify_field
from modules.vacancy_contract import readiness


def lever_url(url):
    parts = urlsplit(url or '')
    if parts.scheme != 'https' or parts.netloc != 'jobs.lever.co':
        return None
    match = re.fullmatch(r'/([\w-]+)/([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})(?:/apply)?/?', parts.path, re.I)
    return f'https://jobs.lever.co/{match[1]}/{match[2]}/apply' if match else None


def target_form(job):
    original = lever_url(job.get('job_url'))
    verified = json_object(job.get('evidence')).get('verification') or {}
    return original if original and original == lever_url(verified.get('application_url')) else None


def matches_preferences(job, profile):
    def words(value):
        value = str(value).casefold().replace('machine learning', 'ml').replace('artificial intelligence', 'ai')
        return ' ' + ' '.join(re.findall(r'\w+', value)) + ' '

    prefs = profile.get('career_preferences', {})
    title_words = set(words(job.get('title')).split())
    if not any(set(words(role).split()) <= title_words for role in prefs.get('target_roles', []) if words(role).strip()):
        return False
    from modules.opportunity_policy import INDIA
    location = words(job.get('location', '')).replace(' bangalore ', ' bengaluru ').replace(' gurugram ', ' gurgaon ')
    for place in prefs.get('preferred_locations', []):
        if 'remote' in place.lower():
            allowed = {'remote_worldwide'} if 'worldwide' in place.lower() else {'remote_worldwide', 'remote_india'}
            if job.get('remote_type') in allowed:
                return True
        elif place.lower() in {'india', 'pan-india'} and INDIA.search(location):
            return True
        elif any(words(part.strip()) in location for part in place.split('/') if part.strip()):
            return True
    return False


def eligible_candidates(job_id=None):
    from db.database import ApplicationSession, JobPosting, SessionLocal
    profile = load_candidate_profile()
    with SessionLocal() as db:
        previous = db.query(ApplicationSession).filter(ApplicationSession.job_id == JobPosting.job_id)
        if job_id:
            from sqlalchemy import or_
            previous = previous.filter(or_(ApplicationSession.automatic_url.is_(None),
                ApplicationSession.submit_started_at.isnot(None),
                ~ApplicationSession.status.in_(['NEEDS_INPUT', 'NEEDS_LOGIN', 'NEEDS_REAPPROVAL'])))
        query = db.query(JobPosting).filter(
            JobPosting.availability_status == 'OPEN',
            JobPosting.job_url.like('https://jobs.lever.co/%'),
            ~previous.exists())
        if job_id:
            query = query.filter_by(job_id=job_id)
        rows = query.order_by(JobPosting.posted_at.desc(), JobPosting.created_at.desc()).all()
        from modules.opportunity_policy import assess_opportunity
        eligible = []
        for row in rows:
            job = row.to_dict()
            if not target_form(job):
                continue
            # A recheck can supply a new description after the ingestion-time
            # assessment. Use the same current assessment as the dashboard.
            assessment = assess_opportunity(job, profile)
            job['remote_type'] = assessment['access']['remote_type']
            if matches_preferences(job, profile) and readiness(job, assessment)['shortlist_ready']:
                eligible.append(job)
        return eligible


def submission_enabled():
    return os.getenv('DRY_RUN', 'true').strip().lower() == 'false'


def check_session(session_id, worker, url, *, reserve=False):
    from db.database import ApplicationSession, JobPosting, SessionLocal
    with SessionLocal() as db:
        if reserve:
            db.connection().exec_driver_sql('BEGIN IMMEDIATE')
        session = db.query(ApplicationSession).filter_by(session_id=session_id).one()
        job = db.query(JobPosting).filter_by(job_id=session.job_id).one().to_dict()
        if (not submission_enabled() or session.worker_id != worker or session.status != 'AUTO_FILLING'
                or session.control_action or session.submit_started_at or not session.lease_expires_at
                or session.lease_expires_at <= datetime.utcnow() or session.automatic_url != url
                or target_form(job) != url or not readiness(job)['shortlist_ready']
                or not approval_matches(session.to_dict(), job, require_local_resume=True)):
            raise ValueError('Application paused because the posting, profile, or worker authorization changed.')
        if reserve:
            # Persist intent before the click. A crash or timeout must never replay it.
            session.submit_started_at = datetime.utcnow()
            session.status = 'SUBMISSION_UNCONFIRMED'
            events = json.loads(session.event_log or '[]')
            events.append({'event': 'SUBMISSION_UNCONFIRMED', 'timestamp': session.submit_started_at.isoformat(),
                           'details': {'reason': 'Submission attempted. Check the employer receipt before taking further action.'}})
            session.event_log = json.dumps(events)
            db.query(JobPosting).filter_by(job_id=session.job_id).update({'application_status': session.status})
            db.commit()


async def stage_fields(form, profile):
    personal = profile.get('personal_info', {})
    standard = {'name': 'full_name', 'email': 'email', 'phone': 'phone', 'location': 'location',
                'urls[LinkedIn]': 'linkedin', 'urls[GitHub]': 'github', 'urls[Portfolio]': 'portfolio'}
    answers = profile.get('application_answers', {})
    document = resume_metadata(profile=profile)
    resume = document['path']
    fields = form.locator('input:not([type=hidden]):not([type=submit]):enabled, select:enabled, textarea:enabled')
    checked = []
    names = set()
    for field in await fields.all():
        info = await field.evaluate("""el => ({
            name:el.name, type:el.type, required:el.required || el.getAttribute('aria-required') === 'true',
            label:(el.closest('.application-question')?.querySelector('.application-label')?.innerText ||
                el.labels?.[0]?.innerText || '').replace(/[✱*]/g,'').trim()
        })""")
        name, kind = info['name'], info['type']
        if name == 'resume' and kind == 'file':
            identical = await field.evaluate("""async el => {
                if (el.files.length !== 1) return '';
                const hash = await crypto.subtle.digest('SHA-256', await el.files[0].arrayBuffer());
                return Array.from(new Uint8Array(hash), b => b.toString(16).padStart(2,'0')).join('');
            }""")
            if identical != document['sha256'] or not await verify_field(field, 'upload_resume', resume):
                await field.set_input_files(resume)
            value, action = resume, 'upload_resume'
            if await form.locator('input[name=resumeStorageId]').count():
                from pathlib import Path
                for _ in range(40):
                    receipt = await field.evaluate("""el => ({
                        text:el.closest('.application-question')?.innerText || '',
                        uploaded:!!el.form.elements.resumeStorageId?.value
                    })""")
                    if receipt['uploaded'] and Path(resume).name.casefold() in receipt['text'].casefold() and await verify_field(field, action, value):
                        break
                    await asyncio.sleep(0.25)
                else:
                    raise ValueError('Lever has not confirmed the selected résumé. Review the upload in Chrome.')
        elif not await field.is_visible():
            if info['required']:
                raise ValueError('A required field is hidden. Review the application in Chrome.')
            continue
        elif name in standard and kind in {'text','email','tel','url'}:
            value, action = personal.get(standard[name]), 'fill'
            if not value and not info['required'] and name not in {'name','email'}:
                continue
        elif info['label'] in answers and kind in {'text','textarea','select-one','number'}:
            value = answers[info['label']]
            action = 'select' if kind == 'select-one' else 'fill'
        elif not info['required'] and name in {'comments','org','urls[Twitter]','urls[Other]','urls[Website]'}:
            continue
        else:
            raise ValueError('Review the employer question in Chrome: ' + (info['label'] or name or kind))
        if not value and value != 0:
            raise ValueError('No saved answer for ' + (info['label'] or name))
        if action == 'fill':
            await field.fill(str(value))
        elif action == 'select':
            await field.select_option(label=str(value))
            selected = await field.locator('option:checked').inner_text()
            if selected.strip() != str(value):
                raise ValueError('The employer selection did not match the saved answer.')
            value = await field.input_value()
        checked.append((field, action, str(value)))
        names.add(name)
    if not {'name', 'email', 'resume'} <= names:
        raise ValueError('The form is missing the standard Lever identity or résumé fields.')
    return checked


async def apply_standard_form(page, url, profile, guard):
    from modules.live_dom_applier import detect_security_or_login_gate
    if page.url != url:
        await page.goto(url, wait_until='load', timeout=30000)
    for phase in ('fill', 'submit'):
        gate = await detect_security_or_login_gate(page)
        if gate:
            return 'NEEDS_LOGIN', {'reason': gate['reason'], 'page_url': page.url}
        if page.url.split('?')[0].rstrip('/') != url:
            raise ValueError('The browser left the verified application form.')
        form = page.locator('form#application-form')
        if await form.count() != 1 or not await form.evaluate("""f => f.method.toUpperCase() === 'POST'
                && new URL(f.action || location.href).origin === location.origin
                && new URL(f.action || location.href).pathname === location.pathname"""):
            raise ValueError('The application form or its destination changed.')
        guard(False)
        if phase == 'fill':
            checked = await stage_fields(form, profile)
    button = form.locator('#btn-submit[data-qa="btn-submit"]')
    if await button.count() != 1 or (await button.inner_text()).strip().lower() != 'submit application':
        raise ValueError('The completed form requires review in Chrome.')
    for _ in range(32):
        if await button.is_enabled() and await form.evaluate('f => f.checkValidity()'):
            break
        await asyncio.sleep(0.25)
    else:
        raise ValueError('The employer has not enabled submission or a required answer is invalid.')
    gate = await detect_security_or_login_gate(page)
    if gate:
        return 'NEEDS_LOGIN', {'reason': gate['reason'], 'page_url': page.url}
    baseline = await page.locator('body').inner_text()
    for field, action, value in checked:
        if not await verify_field(field, action, value):
            name = await field.get_attribute('name')
            raise ValueError(f'The employer form changed the saved value for {name}. Review it in Chrome.')
    guard(True)
    await button.click(timeout=8000)
    for _ in range(25):
        text = await page.locator('body').inner_text(timeout=3000)
        receipt = observed_receipt(text, baseline, await form.is_visible(), page.url, url)
        if page.url.split('?')[0] == url.removesuffix('apply') + 'thanks' and not await form.is_visible():
            receipt = receipt or next((line.strip() for line in text.splitlines() if line.strip().casefold() == 'application submitted!'), None)
        if receipt and urlsplit(page.url).path.startswith(urlsplit(url).path.removesuffix('apply')):
            return 'CONFIRMED_SUBMITTED', {'receipt_text': receipt, 'receipt_url': page.url,
                                           'confirmation_source': 'employer_page'}
        await asyncio.sleep(1)
    return 'SUBMISSION_UNCONFIRMED', {'reason': 'Check Chrome for an employer receipt.'}


@asynccontextmanager
async def application_browser(cdp_url, connected_browser):
    if connected_browser is not None:
        yield connected_browser
        return
    from playwright.async_api import async_playwright
    async with async_playwright() as pw:
        yield await pw.chromium.connect_over_cdp(cdp_url, timeout=5000)


async def reconcile_open_receipt(job_id, cdp_url, connected_browser=None):
    """Recover an employer receipt after candidate takeover or a lost response."""
    from db.database import ApplicationSession, SessionLocal, update_application_session_status
    with SessionLocal() as db:
        session = db.query(ApplicationSession).filter_by(job_id=job_id).filter(
            ApplicationSession.automatic_url.isnot(None)).first()
        if not session:
            return False
        if session.status == 'CONFIRMED_SUBMITTED':
            return True
        expected = session.automatic_url.removesuffix('apply') + 'thanks'
        sid = session.session_id
    async with application_browser(cdp_url, connected_browser) as browser:
        for context in browser.contexts:
            for page in context.pages:
                if page.url.split('?')[0] != expected or await page.locator('#application-form').is_visible():
                    continue
                receipt = await page.get_by_text('Application submitted!', exact=True).all_inner_texts()
                if receipt and page.url.split('?')[0] == expected:
                    recorded = update_application_session_status(sid, 'CONFIRMED_SUBMITTED', {
                        'receipt_text': receipt[0], 'receipt_url': expected, 'confirmation_source':'employer_page',
                        'reason':'Observed on the employer confirmation page after the worker paused.'})
                    return recorded['status'] == 'CONFIRMED_SUBMITTED'
    return False


async def run_next(worker, cdp_url, job_id=None, *, connected_browser=None):
    from db.database import (ApplicationSession, SessionLocal, enqueue_application_session,
                             update_application_session_status)
    from modules.discovery_lock import discovery_lock
    with discovery_lock('chrome-staging') as acquired:
        if not acquired:
            return 'Chrome is busy.'
        if job_id and submission_enabled() and await reconcile_open_receipt(job_id, cdp_url, connected_browser):
            return 'Employer receipt recorded. This job has already received your application.'
        if submission_enabled():
            # This process owns the Chrome lock. Recover a previous interrupted fill.
            with SessionLocal() as db:
                abandoned = [s.session_id for s in db.query(ApplicationSession).filter_by(status='AUTO_FILLING').all()]
            for sid in abandoned:
                update_application_session_status(sid, 'NEEDS_INPUT', {'reason': 'Local worker stopped before submission.'})
        jobs = eligible_candidates(job_id)
        if not jobs:
            return 'No verified Lever vacancies currently match the saved roles and locations.'
        job = jobs[0]
        if not submission_enabled():
            return f"Dry run: {len(jobs)} eligible. Next: {job['title']} at {job['company']}. No browser actions."
        url = target_form(job)
        async with application_browser(cdp_url, connected_browser) as browser:
            if not browser.contexts:
                return 'Open the configured Chrome profile first.'
            resume_metadata()
            session = None
            if job_id:
                from datetime import timedelta
                from modules.application_approval import approval_snapshot
                with SessionLocal() as db:
                    db.connection().exec_driver_sql('BEGIN IMMEDIATE')
                    paused = db.query(ApplicationSession).filter_by(job_id=job_id, automatic_url=url,
                        submit_started_at=None).filter(ApplicationSession.status.in_(
                        ['NEEDS_INPUT','NEEDS_LOGIN','NEEDS_REAPPROVAL'])).first()
                    if paused:
                        for key, value in approval_snapshot(job, require_local_resume=True).items():
                            setattr(paused, key, value)
                        paused.approved_by = 'local_auto_apply'
                        paused.worker_id, paused.status, paused.control_action = worker, 'AUTO_FILLING', None
                        paused.worker_heartbeat_at = datetime.utcnow()
                        paused.lease_expires_at = paused.worker_heartbeat_at + timedelta(minutes=5)
                        db.commit()
                        session = paused.to_dict()
            resume_tab = bool(session)
            if not session:
                session = enqueue_application_session(job['job_id'], automatic_url=url, worker_id=worker)
            sid = session['session_id']
            try:
                context = browser.contexts[0]
                existing = [p for p in context.pages if p.url == url] if resume_tab else []
                page = existing[0] if len(existing) == 1 else await context.new_page()
                await page.bring_to_front()
                status, evidence = await apply_standard_form(page, url, load_candidate_profile(),
                    lambda reserve: check_session(sid, worker, url, reserve=reserve))
            except Exception as error:
                with SessionLocal() as db:
                    attempted = db.query(ApplicationSession).filter_by(session_id=sid).one().submit_started_at
                status = 'SUBMISSION_UNCONFIRMED' if attempted else 'NEEDS_INPUT'
                evidence = {'reason': str(error) if isinstance(error, ValueError) else 'Chrome could not complete the operation. Review the open application.'}
            recorded = update_application_session_status(sid, status, evidence)
            with SessionLocal() as db:
                row = db.query(ApplicationSession).filter_by(session_id=sid, worker_id=worker).first()
                if row:
                    row.lease_expires_at = None
                    row.worker_heartbeat_at = None
                    db.commit()
            return f"{job['title']} at {job['company']}: {recorded['status']}."
