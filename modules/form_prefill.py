"""Check one selected vacancy and fill its application in the candidate's personal Chrome."""
import re
from urllib.parse import urldefrag, urlsplit

from db.database import (ApplicationSession, SessionLocal, enqueue_application_session,
                         get_job_by_id, update_application_session_status)
from modules.application_approval import approval_matches
from modules.candidate import load_candidate_profile, resume_metadata
from modules.discovery_lock import discovery_lock
from modules.live_dom_applier import detect_security_or_login_gate
from modules.personal_chrome import personal_endpoint
from modules.staging_checks import verify_field
from modules.vacancy_contract import is_user_stopped, requested_form_url, verification_status


def field_key(value):
    return ' '.join(re.findall(r'[a-z0-9]+', str(value or '').casefold().replace('résumé', 'resume')))


def saved_answers(profile):
    person = profile.get('personal_info', {})
    name = str(person.get('full_name') or '').split()
    answers = {}
    for value, labels in (
        (person.get('full_name'), ('name','full name','your full name')),
        (' '.join(name[:1]), ('first name','given name')),
        (' '.join(name[1:]), ('last name','family name','surname')),
        (person.get('email'), ('email','email address','your email')),
        (person.get('phone'), ('phone','tel','phone number','mobile number')),
        (person.get('location'), ('location','current location','present location')),
        (person.get('linkedin'), ('linkedin','linkedin url','linkedin profile','linkedin profile url','urls linkedin','linkdin profile')),
        (person.get('github'), ('github','github url','github profile','urls github')),
        (person.get('portfolio'), ('portfolio','portfolio url','portfolio website','urls portfolio')),
        (profile.get('custom_answers', {}).get('current_organization'), ('current company','current organization')),
    ):
        if value:
            answers.update(dict.fromkeys(labels, str(value)))
    for question, value in profile.get('application_answers', {}).items():
        if value is not None and str(value).strip():
            answers[field_key(question)] = str(value)
    return answers


FIELD_INFO = """el => {
    const label = el.labels?.[0]?.innerText || el.getAttribute('aria-label') ||
        el.closest('.application-question')?.querySelector('.application-label')?.innerText || '';
    return {label, name:el.name, id:el.id, autocomplete:el.autocomplete, type:el.type,
        filled:!!el.value, required:el.required || el.getAttribute('aria-required') === 'true',
        readonly:el.readOnly, files:el.files?.length || 0};
}"""


async def fill_form(page, url, profile, guard):
    from playwright.async_api import TimeoutError as BrowserTimeout
    def on_form():
        return urldefrag(page.url).url.rstrip('/') == urldefrag(url).url.rstrip('/')

    gate = await detect_security_or_login_gate(page)
    if gate:
        return 'NEEDS_LOGIN', 'Complete the verification or sign-in in Chrome, then click Autofill again.'
    if not on_form():
        return 'NEEDS_REAPPROVAL', 'The employer redirected to a different page. Recheck the application link.'
    container = '.ashby-application-form-container' if urlsplit(url).hostname == 'jobs.ashbyhq.com' else 'form'
    forms = page.locator(container).filter(has=page.locator('input[type=email], input[type=file], input[autocomplete=email]'))
    try:
        await forms.first.wait_for(state='visible', timeout=12000)
    except BrowserTimeout:
        if await detect_security_or_login_gate(page):
            return 'NEEDS_LOGIN', 'Complete the verification in Chrome, then click Autofill again.'
        return 'NEEDS_INPUT', 'The employer page opened in Chrome. Its application fields could not be identified.'
    if await forms.count() != 1:
        return 'NEEDS_INPUT', 'The employer page has multiple forms. Select the application in Chrome.'
    answers = saved_answers(profile)
    filled = 0
    missing = []
    fields = forms.locator('input:enabled:not([type=hidden]), select:enabled, textarea:enabled')
    for field in await fields.element_handles():
        info = await field.evaluate(FIELD_INFO)
        kind = info['type']
        if info['readonly'] or kind in {'hidden','submit','button','reset','password','search'}:
            continue
        if info['filled'] and kind not in {'checkbox','radio'}:
            continue
        if kind != 'file' and not await field.is_visible():
            continue
        label = field_key(info['label'])
        keys = [label] if label else [field_key(info['name']), field_key(info['id']).removeprefix('systemfield '),
                                      field_key(info['autocomplete'])]
        # An explicit question takes precedence over an ambiguous input name or type.
        value = next((answers[key] for key in keys if key in answers), None)
        upload = kind == 'file' and any(re.search(r'\b(?:resume|cv)\b', key) for key in keys)
        if not upload and (value is None or kind not in {'text','textarea','email','tel','url','number','select-one'}):
            if info['required'] and (kind not in {'checkbox','radio'} or not await field.is_checked()):
                missing.append(info['label'] or info['name'] or 'Employer question')
            continue
        if not on_form() or not await field.evaluate('el => el.isConnected') or not guard():
            return 'NEEDS_REAPPROVAL', 'The form or your saved application changed. Check it again before continuing.'
        if await detect_security_or_login_gate(page):
            return 'NEEDS_LOGIN', 'Complete the verification in Chrome, then click Autofill again.'
        if upload:
            value = resume_metadata(profile=profile)['path']
            await field.set_input_files(value)
            action = 'upload_resume'
        elif kind == 'select-one':
            selected = await field.select_option(label=value, timeout=1500) if await field.evaluate(
                '(el, value) => Array.from(el.options).some(o => o.label === value)', value) else []
            if not selected:
                missing.append(info['label'] or info['name'])
                continue
            value, action = selected[0], 'select'
        else:
            await field.fill(value)
            action = 'fill'
        if await verify_field(field, action, value):
            filled += 1
        else:
            missing.append(info['label'] or info['name'] or 'Employer field')
    if missing:
        return 'NEEDS_INPUT', f'Filled {filled} fields. Review in Chrome: ' + ', '.join(dict.fromkeys(missing))[:220]
    if not filled:
        return 'NEEDS_INPUT', 'No new fields were filled. Review the existing answers and remaining fields in Chrome.'
    return 'STAGED', f'Filled {filled} new fields. Review the application in Chrome before submitting.'


async def check_and_prefill(job_id):
    from playwright.async_api import Error, async_playwright
    from modules.url_validator import audit_and_update_job_availability
    from modules.employer_jd import employer_posting_url, refresh_employer_jds
    job = get_job_by_id(job_id)
    if not job:
        raise LookupError('This opportunity is missing from the local workspace.')
    if is_user_stopped(job) or job.get('availability_status') == 'CLOSED':
        raise ValueError('This role is closed or already has a recorded decision.')
    if verification_status(job)[0] != 'OPEN':
        if employer_posting_url(job):
            result = await refresh_employer_jds(job_ids=[job_id])
            if result.get('status') == 'already_running':
                raise ValueError('The employer-page check is already running. Try again in a moment.')
            if result.get('status') == 'browser_unavailable':
                await audit_and_update_job_availability(job_ids=[job_id], concurrency=1)
        else:
            await audit_and_update_job_availability(job_ids=[job_id], concurrency=1)
        job = get_job_by_id(job_id)
    url = requested_form_url(job)
    endpoint = personal_endpoint()
    if not endpoint:
        raise ValueError('Open your personal Chrome window and enable remote debugging for this browser instance.')
    with discovery_lock('chrome-staging') as acquired:
        if not acquired:
            raise ValueError('Another application is using Chrome. Try again when it finishes filling.')
        session = enqueue_application_session(job_id, prefill_url=url, worker_id='dashboard_prefill')
        if session['approved_by'] != 'candidate_prefill' or session['status'] != 'PREFILLING':
            raise ValueError('This job already has an active application. Open Applications to see its status.')
        sid = session['session_id']
        def guard():
            with SessionLocal() as db:
                row = db.query(ApplicationSession).filter_by(session_id=sid, status='PREFILLING').first()
                return bool(row and approval_matches(session, get_job_by_id(job_id), require_local_resume=True))
        try:
            async with async_playwright() as pw:
                browser = await pw.chromium.connect_over_cdp(endpoint, timeout=18000, no_defaults=True)
                if not browser.contexts:
                    raise ValueError('Open a regular personal Chrome window and try again.')
                context = browser.contexts[0]
                page = next((p for p in context.pages if p.url == url), None)
                if page is None:
                    page = await context.new_page()
                    await page.goto(url, wait_until='domcontentloaded', timeout=25000)
                await page.bring_to_front()
                status, reason = await fill_form(page, url, load_candidate_profile(), guard)
        except Error:
            status, reason = 'NEEDS_INPUT', 'Chrome could not finish opening or filling the form. Check the window and its connection prompt, then retry.'
        except (ValueError, OSError) as error:
            status, reason = 'NEEDS_INPUT', str(error)
        except Exception:
            status, reason = 'FAILED', 'The form could not be filled. Review the open tab and try again.'
        stored = update_application_session_status(sid, status, {'reason': reason})
        return {'status': stored['status'], 'message': reason if stored['status'] == status else 'Application cancelled.', 'session_id': sid}


async def submit_selected_lever(job_id):
    from modules.lever_application import eligible_candidates, run_next, submission_enabled
    from playwright.async_api import Error, async_playwright
    if not submission_enabled():
        raise ValueError('Automatic submission is off for this workspace. Use Autofill in Chrome.')
    if not eligible_candidates(job_id):
        raise ValueError('This job is not eligible for automatic submission or already has an application. Check its details.')
    endpoint = personal_endpoint()
    if not endpoint:
        raise ValueError('Open your personal Chrome window before starting this application.')
    try:
        async with async_playwright() as pw:
            browser = await pw.chromium.connect_over_cdp(endpoint, timeout=18000, no_defaults=True)
            message = await run_next('dashboard_auto_apply', None, job_id, connected_browser=browser)
    except Error as error:
        raise ValueError('Chrome could not complete the request. Check Applications for the recorded status.') from error
    return {'message': message}
