"""Evidence contract shared by persistence, projections, exports and approvals.

Eligibility describes candidate requirements. Readiness additionally requires an
identified target employer and a recent, source-bound application check.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from modules.job_serialization import json_object
from modules.web_safety import public_job_url

POLICY_PATH = Path(__file__).resolve().parents[1] / 'config/employer_policy.json'
CONTRACT_VERSION = 'vacancy-v1'
SOURCE_TYPES = {'jobspy', 'page_fetch', 'ats_api', 'employer_api'}
_EMPLOYER_POLICY_CACHE = {'path': None, 'mtime_ns': None, 'data': None}
_POLICY_DIGEST_CACHE = {}
STOP_STATUSES = {
    'ARCHIVED', 'ARCHIVED_CLOSED', 'REJECTED_BY_USER', 'REJECTED',
    'APPLIED', 'USER_APPLIED', 'APPLIED_SUCCESSFULLY', 'CONFIRMED_SUBMITTED', 'APPLIED_CONFIRMED',
    'SKIPPED', 'DISMISSED', 'CANCELLED'
}
USER_DECISION_STATUSES = {'APPLIED', 'DISMISSED', 'ARCHIVED', 'REJECTED', 'SKIPPED'}


def policy_digest(path: Path | None = None) -> str:
    target = path or POLICY_PATH
    try:
        st = target.stat()
    except OSError:
        return 'default'
    key = str(target)
    cached = _POLICY_DIGEST_CACHE.get(key)
    if cached and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
        return cached[2]
    try:
        if target.is_file():
            digest = hashlib.sha256(target.read_bytes()).hexdigest()[:16]
            _POLICY_DIGEST_CACHE[key] = (st.st_mtime_ns, st.st_size, digest)
            return digest
    except OSError:
        pass
    return 'default'


def posting_fingerprint(job: dict) -> str:
    evidence = json_object(job.get('evidence'))
    raw_country = str(job.get('country') or '').strip()
    payload = {
        'title': str(job.get('title') or '').strip(),
        'company': str(job.get('company') or '').strip(),
        'description': str(job.get('description') or '').strip(),
        'location': str(job.get('location') or '').strip(),
        'country': '' if raw_country.lower() == 'unknown' else raw_country,
        'track': str(job.get('track') or '').strip().lower(),
        'job_url': str(job.get('job_url') or '').strip(),
        'experience_range_raw': str(job.get('experience_range_raw') or '').strip(),
        'lead_only': bool(job.get('lead_only')),
        'valid_through': str(evidence.get('valid_through') or '').strip(),
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode('utf-8')).hexdigest()[:24]


def utc_time(value):
    if not value:
        return None
    try:
        parsed = value if isinstance(value, datetime) else datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)
    except (ValueError, TypeError):
        return None


def content_digest(description):
    return hashlib.sha256(str(description or '').strip().encode('utf-8')).hexdigest()


def is_saved_employer_preview(job, text):
    capture = json_object(json_object(job.get('evidence')).get('employer_jd'))
    return bool(capture.get('preview_hash') and capture['preview_hash'] == content_digest(text)
                and capture.get('content_hash') == content_digest(job.get('description')))


def employer_key(name):
    return re.sub(r'[^a-z0-9]+', ' ', str(name or '').lower()).strip()


def _load_employer_policy():
    target = POLICY_PATH
    try:
        mtime_ns = target.stat().st_mtime_ns
    except OSError:
        mtime_ns = None
    if _EMPLOYER_POLICY_CACHE['path'] == target and _EMPLOYER_POLICY_CACHE['mtime_ns'] == mtime_ns and _EMPLOYER_POLICY_CACHE['data'] is not None:
        return _EMPLOYER_POLICY_CACHE['data']
    data = json.loads(target.read_text(encoding='utf-8'))
    data['_excluded_keys'] = tuple(k for k in (employer_key(x) for x in data.get('excluded_names', [])) if k)
    data['_included_keys'] = frozenset(k for k in (employer_key(x) for x in data.get('included_employers', [])) if k)
    data['_excluded_domains'] = tuple(str(d or '').lower() for d in data.get('excluded_domains', []) if d)
    _EMPLOYER_POLICY_CACHE.update(path=target, mtime_ns=mtime_ns, data=data)
    return data


def employer_assessment(job):
    policy = _load_employer_policy()
    name = employer_key(job.get('company'))
    for key in policy['_excluded_keys']:
        if name == key or name.startswith(key + ' '):
            return {'status': 'EXCLUDED', 'reason': 'Employer excluded by your targeting preferences.', 'version': policy['version']}
    evidence = json_object(job.get('evidence'))
    employer = json_object(evidence.get('employer'))
    domain = (urlsplit(str(employer.get('source_url') or '')).hostname or '').lower()
    if domain and any(domain == d or domain.endswith('.' + d) for d in policy['_excluded_domains']):
        return {'status': 'EXCLUDED', 'reason': 'Employer domain excluded by your targeting preferences.', 'version': policy['version']}
    sourced = bool(public_job_url(employer.get('source_url', '')) and utc_time(employer.get('observed_at')) and employer.get('quote'))
    if name and name in policy['_included_keys']:
        return {'status': 'TARGET', 'reason': 'Employer explicitly included in your preferences.', 'version': policy['version']}
    if sourced and employer_key(employer.get('name')) == name:
        category = employer.get('category')
        size = employer.get('employee_count_max')
        if category in {'research', 'government', 'nonprofit'} or (
            category in {'startup', 'private', 'sme', 'boutique_lab'}
            and (isinstance(size, (int, float)) and 0 < size <= policy['maximum_private_employees'])
        ):
            return {'status': 'TARGET', 'reason': 'Employer classification has public source evidence.', 'version': policy['version']}
        if isinstance(size, (int, float)) and size > policy['maximum_private_employees']:
            return {'status': 'EXCLUDED', 'reason': 'Employer exceeds your configured organization-size preference.', 'version': policy['version']}
    return {'status': 'NEEDS_REVIEW', 'reason': 'Employer size/type has not been established; kept as an organization lead.', 'version': policy['version']}


AGGREGATOR_HOSTS = {
    'ottoroles.com', 'weekday.works', 'nextknock.in', 'aistartupjobs.com', 'haystackapp.io',
    'myjobb.ai', 'velza.com', 'metaintro.com', 'verticeshq.com', 'abljobs.com', 'thegenioprep.com',
    'qarera.com', 'jobsbylevel.com', 'landed.jobs', 'nextraise.ai', 'rezifi.com', 'jobrxiv.org',
    'opentrain.ai', 'urbanodx.com', 'carbontalent.carbondatasolutions.com', 'imdb.com', '5newsonline.com',
    'realtor.com', 'support.esri.com', 'learn.arcgis.com', 'cloud.google.com', 'aboutamazon.com',
}


def specific_posting_url(url):
    """A syntactic prerequisite, never proof of a real or open vacancy."""
    if not public_job_url(url):
        return False
    parts = urlsplit(url)
    host = parts.hostname.lower()
    if any(host == agg or host.endswith('.' + agg) for agg in AGGREGATOR_HOSTS):
        return False
    path = parts.path.rstrip('/').lower()
    query = parse_qs(parts.query)
    if host.endswith('linkedin.com'):
        return bool(re.fullmatch(r'/jobs/view/(?:[^/]*-)?\d+', path))
    if host.endswith('indeed.com'):
        return path == '/viewjob' and bool(query.get('jk'))
    if host in {'jobs.lever.co', 'jobs.ashbyhq.com'}:
        return len(path.strip('/').split('/')) >= 2
    if host in {'boards.greenhouse.io', 'job-boards.greenhouse.io'}:
        return bool(re.search(r'/jobs/\d+$', path))
    if not path or path in {'/careers', '/career', '/jobs', '/join-us', '/opportunities', '/recruitment'}:
        return False
    if re.search(r'/(search|blog|news|articles?|tutorials?|about|services?|insights?|white-papers?|topics?|think|learn|hire-us|hire-[^/]+|industries|employee-spotlight)(/|$)', path):
        return False
    if re.search(r'/jobs/(?:[^/]+-)?jobs(?:-in-|/|$)|/jobs/(?:locations|skills|country|category)/', path):
        return False
    return bool(re.search(r'/(jobs?|remote-jobs|careers?|positions?|requisitions?|opportunities|recruitment)/[^/]+', path)
                or '/job-listings-' in path or path.endswith('.pdf'))


def verification_status(job, now=None):
    now = now or datetime.now(timezone.utc)
    check = json_object(json_object(job.get('evidence')).get('verification'))
    checked = utc_time(check.get('checked_at'))
    expires = utc_time(check.get('expires_at'))
    next_retry = utc_time(check.get('next_retry_at'))
    state = str(check.get('state') or 'UNKNOWN').upper()
    if not checked or checked > now:
        return 'UNKNOWN', 'A current availability check is required.'
    if check.get('checked_url') != job.get('job_url'):
        return 'UNKNOWN', 'Availability evidence belongs to a different posting URL.'
    # Confirmed closure must not revert to UNKNOWN simply because an open TTL was absent or elapsed.
    if state == 'CLOSED':
        return 'CLOSED', str(check.get('reason') or 'The posting is closed.')
    # Blocked / login-required checks persist their outcome for retry scheduling, never OPEN.
    if state in {'BLOCKED', 'NEEDS_LOGIN'}:
        retry_horizon = next_retry or expires
        if retry_horizon is None or retry_horizon > now or (now - checked).total_seconds() <= 21600:
            return state, str(check.get('reason') or f'Availability check outcome: {state.lower()}.')
        return 'UNKNOWN', 'Availability retry window elapsed; recheck scheduled.'
    if not expires or expires <= now or expires <= checked:
        return 'UNKNOWN', 'A current availability check with expiry is required.'
    if check.get('content_hash') != content_digest(job.get('description')):
        return 'UNKNOWN', 'The posting changed or has no source-bound verification.'
    if state != 'OPEN':
        return 'UNKNOWN', str(check.get('reason') or 'Availability is not confirmed.')
    if not check.get('identity_verified') or not public_job_url(check.get('application_url', '')):
        return 'UNKNOWN', 'The exact role and its application route have not been verified.'
    if check.get('application_route_verified') is not True:
        return 'UNKNOWN', 'The linked application form has not been verified.'
    if employer_key(check.get('company')) != employer_key(job.get('company')):
        return 'UNKNOWN', 'Availability evidence does not identify the same employer.'
    if employer_key(check.get('title')) != employer_key(job.get('title')):
        return 'UNKNOWN', 'Availability evidence does not identify the same role.'
    return 'OPEN', str(check.get('reason') or 'The employer application route was verified.')


def is_user_stopped(job: dict) -> bool:
    status = str(job.get('status') or '').upper()
    decision = str(job.get('decision_status') or '').upper()
    app_status = str(job.get('application_status') or '').upper()
    return (
        status in STOP_STATUSES
        or decision in USER_DECISION_STATUSES
        or app_status in {'APPLIED_CONFIRMED', 'CONFIRMED_SUBMITTED', 'SELF_REPORTED'}
    )


def readiness(job, assessment=None):
    if assessment is None:
        from modules.candidate import load_candidate_profile
        from modules.opportunity_policy import assess_opportunity
        assessment = assess_opportunity(job, load_candidate_profile())
    employer = employer_assessment(job)
    evidence = json_object(job.get('evidence'))
    check = json_object(evidence.get('verification'))
    # Small employers may publish a single vacancy at an unusual path. In that
    # case a scoped JobPosting extraction may establish identity, not URL words.
    identity = specific_posting_url(job.get('job_url', '')) or (
        public_job_url(job.get('job_url', '')) and check.get('identity_verified') and check.get('single_posting'))
    full = (len(str(job.get('description') or '').strip()) >= 200 and not job.get('lead_only')
            and job.get('description_source') in SOURCE_TYPES)
    reasons = list(assessment.get('reasons', []))
    if employer['status'] != 'TARGET':
        reasons.append(employer['reason'])
    if not identity:
        reasons.append('A specific employer posting is required; this link is only a lead.')
    if not full:
        reasons.append('Full source requirements have not been captured.')
    availability, reason = verification_status(job)
    if availability != 'OPEN':
        reasons.append(reason)
    inactive = is_user_stopped(job)
    if inactive:
        reasons.append('Your existing decision or application history prevents a new application.')
    ready = bool(assessment.get('status') == 'ELIGIBLE' and employer['status'] == 'TARGET'
                 and identity and full and availability == 'OPEN' and not inactive)
    return {'shortlist_ready': ready, 'employer': employer, 'availability_status': availability,
            'full_description': full, 'review_reasons': list(dict.fromkeys(reasons)), 'contract_version': CONTRACT_VERSION}


def requested_form_url(job):
    """A candidate can fill a checked form while a targeting preference is still under review."""
    from modules.candidate import load_candidate_profile
    from modules.opportunity_policy import assess_opportunity
    if is_user_stopped(job) or job.get('availability_status') == 'CLOSED':
        raise ValueError('This role is closed or already has a recorded decision.')
    assessment = assess_opportunity(job, load_candidate_profile())
    if assessment['status'] == 'INELIGIBLE':
        raise ValueError(assessment['summary'])
    state, reason = verification_status(job)
    if state != 'OPEN':
        check = json_object(json_object(job.get('evidence')).get('verification'))
        if state == 'UNKNOWN' and check.get('state') == 'UNKNOWN':
            reason = check.get('reason') or reason
        raise ValueError(reason)
    url = json_object(json_object(job.get('evidence')).get('verification'))['application_url']
    if not url.startswith('https://'):
        raise ValueError('A verified HTTPS application form is required.')
    return url
