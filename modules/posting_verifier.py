"""Extract one actual posting and verify its published application route."""
import html as _html
import json
import re
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

from modules.opportunity_policy import plain_text
from modules.vacancy_contract import content_digest, employer_key, specific_posting_url, utc_time
from modules.web_safety import public_job_url


class PostingPage(HTMLParser):
    def __init__(self, html):
        super().__init__(convert_charrefs=True)
        self.scripts = []
        self.links = []
        self.headings = []
        self.fields = []
        self.text = []
        self._script = None
        self._skip = 0
        self._anchor = None
        self._heading = None
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in {'input', 'textarea', 'select'}:
            self.fields.append({'tag': tag, **attrs})
        if tag in {'script', 'style', 'nav', 'footer'}:
            self._skip += 1
        if tag == 'script' and 'ld+json' in attrs.get('type', ''):
            self._script = ''
        if tag == 'a':
            self._anchor = {'url': attrs.get('href', ''), 'text': ''}
        if tag in {'h1', 'title'}:
            self._heading = ''

    def handle_data(self, data):
        if self._script is not None:
            self._script += data
        if self._skip:
            return
        self.text.append(data)
        if self._anchor is not None:
            self._anchor['text'] += data
        if self._heading is not None:
            self._heading += data

    def handle_endtag(self, tag):
        if tag == 'script' and self._script is not None:
            self.scripts.append(self._script)
            self._script = None
        if tag in {'script', 'style', 'nav', 'footer'}:
            self._skip = max(0, self._skip - 1)
        if tag == 'a' and self._anchor is not None:
            self.links.append(self._anchor)
            self._anchor = None
        if tag in {'h1', 'title'} and self._heading is not None:
            self.headings.append(self._heading.strip())
            self._heading = None


def structured_postings(page):
    jobs = []
    def walk(obj):
        if isinstance(obj, list):
            for child in obj:
                walk(child)
        elif isinstance(obj, dict):
            kinds = obj.get('@type', [])
            if kinds == 'JobPosting' or isinstance(kinds, list) and 'JobPosting' in kinds:
                jobs.append(obj)
            for key in ('@graph', 'mainEntity', 'itemListElement', 'item'):
                if key in obj:
                    walk(obj[key])
    for script in page.scripts:
        try:
            walk(json.loads(script))
        except ValueError:
            continue
    return jobs


def _clean_text(value: str) -> str:
    return plain_text(_html.unescape(str(value or ''))).strip()


def _company_stem(name: str) -> str:
    tokens = employer_key(name).split()
    suffixes = {'ai', 'inc', 'llc', 'ltd', 'pvt', 'private', 'limited', 'corp', 'corporation', 'labs', 'technologies', 'technology'}
    while len(tokens) > 1 and tokens[-1] in suffixes:
        tokens.pop()
    return ' '.join(tokens)


def _same_employer(actual: str, expected: str) -> bool:
    a, e = employer_key(actual), employer_key(expected)
    if not (a and e):
        return False
    return a == e or (_company_stem(actual) == _company_stem(expected) and len(_company_stem(actual)) >= 3)


def _ashby_app_url(html: str, url: str):
    """Extract an Ashby posting / application link when embedded in a career site or SPA."""
    host = (urlsplit(url).hostname or '').lower()
    m_self = re.fullmatch(r'/([^/]+)/([0-9a-f-]{8,})(/application)?', urlsplit(url).path.rstrip('/'), re.I)
    if host == 'jobs.ashbyhq.com' and m_self and ('__appData' in html or 'ashby' in html.lower()):
        org, pid = m_self.group(1), m_self.group(2)
        return f'https://jobs.ashbyhq.com/{org}/{pid}/application', org, pid
    match = re.search(r'https://jobs\.ashbyhq\.com/([A-Za-z0-9_.-]+)/([0-9a-f-]{8,})(?:/application)?', html, re.I)
    if match:
        org, pid = match.group(1), match.group(2)
        return f'https://jobs.ashbyhq.com/{org}/{pid}/application', org, pid
    return None, None, None


def ashby_form_has_fields(form_data: dict) -> bool:
    """Confirm Ashby ApiJobPosting applicationForm defines applicant email and name/resume inputs."""
    if not isinstance(form_data, dict):
        return False
    fields = []
    for sec in (form_data.get('sections') or []):
        for entry in (sec.get('fieldEntries') or []):
            fld = entry.get('field') or {}
            if not fld.get('isDeactivated'):
                fields.append(fld)
    for entry in (form_data.get('fieldEntries') or []):
        fld = entry.get('field') or {}
        if not fld.get('isDeactivated'):
            fields.append(fld)
    if not fields:
        return False
    tokens = [f"{f.get('type','')} {f.get('path','')} {f.get('humanReadablePath','')} {f.get('title','')}".lower() for f in fields]
    has_email = any('email' in t for t in tokens)
    has_name_or_resume = any('name' in t or 'resume' in t or 'cv' in t or f.get('type') == 'File' for t, f in zip(tokens, fields))
    return has_email and has_name_or_resume


def inspect_posting(html, url, expected_title='', expected_company=''):
    page = PostingPage(html)
    text = plain_text(' '.join(page.text))
    jobs = structured_postings(page)
    selected = [j for j in jobs if employer_key(_clean_text(j.get('title'))) == employer_key(expected_title)]
    item = selected[0] if len(selected) == 1 else jobs[0] if len(jobs) == 1 and not expected_title else None
    actual_title = _clean_text(item.get('title')) if item else _clean_text(expected_title)
    organization = (item or {}).get('hiringOrganization') or {}
    actual_company = _clean_text(organization.get('name', '') if isinstance(organization, dict) else str(organization))
    exp_title_key = employer_key(_clean_text(expected_title))
    title_matches = (bool(item) or any(exp_title_key == employer_key(_clean_text(h))
                     or employer_key(_clean_text(h)).startswith(exp_title_key + ' ') for h in page.headings)) if exp_title_key else False
    exp_comp_key = employer_key(_clean_text(expected_company))
    company_matches = bool(exp_comp_key and (
        _same_employer(actual_company, expected_company)
        or not actual_company and re.search(r'\b' + re.escape(exp_comp_key) + r'\b', employer_key(text))))
    returned_company = expected_company if company_matches and _same_employer(actual_company, expected_company) else (actual_company or expected_company)
    description = plain_text((item or {}).get('description') or text)
    deadline = utc_time((item or {}).get('validThrough'))
    closed = bool(re.search(r'no longer (?:accepting|taking) applications|(?:this job|this position|this role|this vacancy|this posting) (?:is|has been) (?:closed|filled|expired|no longer open)|applications are now closed|application deadline has passed', description, re.I))
    if deadline and deadline <= datetime.now(timezone.utc):
        closed = True
    applications = [urljoin(url, a['url']) for a in page.links
                    if re.search(r'\bapply(?: now| for this (?:job|role|position))?\b', a['text'], re.I)
                    and a['url'] and not a['url'].startswith(('#', 'javascript:'))]
    applications = [u for u in applications if public_job_url(u)]
    ashby_app, ashby_org, ashby_id = _ashby_app_url(html, url)
    if not applications and ashby_app and public_job_url(ashby_app):
        applications = [ashby_app]
    form_verified = application_form_present(page)
    if form_verified and not applications:
        applications = [url]
    specific = specific_posting_url(url) or len(jobs) == 1
    identity = bool(specific and title_matches and company_matches and len(description) >= 200)
    state = 'CLOSED' if closed else 'OPEN' if identity and applications else 'UNKNOWN'
    if re.search(r'captcha|verify (?:that )?you are human|checking your browser', text, re.I):
        state = 'BLOCKED'
    elif re.search(r'^(?:sign in|log in) to (?:view|continue)', text, re.I):
        state = 'NEEDS_LOGIN'
    reason = ('The posting states that applications are closed.' if closed else
              'Specific employer, role and application link observed.' if state == 'OPEN' else
              'Specific employer, role and active application route could not all be established.')
    return {'state': state, 'identity_verified': identity, 'single_posting': len(jobs) == 1,
            'title': actual_title, 'company': returned_company,
            'description': description, 'application_url': applications[0] if applications else None,
            'application_route_verified': form_verified,
            'ashby_org': ashby_org, 'ashby_posting_id': ashby_id,
            'reason': reason, 'page_title': page.headings[0] if page.headings else '',
            'is_generic_landing': not specific}


def application_form_present(page):
    fields = page.fields
    def field_tokens(f):
        return ' '.join(str(f.get(k) or '') for k in ('name', 'id', 'aria-label', 'placeholder', 'autocomplete', 'data-qa')).lower()
    has_email = any(f.get('type') == 'email' or 'email' in field_tokens(f) for f in fields)
    has_resume = any(f.get('type') == 'file' for f in fields)
    has_name = any('name' in field_tokens(f) for f in fields)
    return has_email and (has_resume or has_name) and not any(f.get('type') == 'password' for f in fields)


def make_verification(job, result, hours=24):
    now = datetime.now(timezone.utc)
    state = str(result.get('state', 'UNKNOWN')).upper()
    is_open_verified = (state == 'OPEN' and bool(result.get('identity_verified')) and bool(result.get('application_route_verified')))
    expires_at = (now + timedelta(hours=hours)).isoformat() if is_open_verified else None
    next_retry_at = (now + timedelta(hours=6)).isoformat() if state in {'BLOCKED', 'NEEDS_LOGIN', 'UNKNOWN'} else None
    return {**{key: result.get(key) for key in ('identity_verified', 'single_posting', 'application_url', 'application_route_verified', 'reason', 'title', 'company')},
            'state': state, 'checked_url': job.get('job_url'),
            'final_url': result.get('url', job.get('job_url')), 'checked_at': now.isoformat(),
            'expires_at': expires_at,
            'next_retry_at': next_retry_at,
            'content_hash': content_digest(job.get('description')), 'method': 'posting-page-v2'}
