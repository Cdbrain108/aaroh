"""Deduplicate source requisitions while preserving distinct roles and decisions.

Similar employer, title and city values alone do not establish vacancy identity.
"""
import re
from modules.ingest import clean_url, extract_canonical_requisition_id

_STRONG_ROLE_RE = re.compile(
    r"\b(engineer|developer|scientist|researcher|intern|internship|fellow|analyst|architect|specialist|associate|designer|trainer|mentor|representative|marketer|recruiter|manager|director|co[- ]?founders?|tutor|consultant|administrator|executive|coordinator|apprentice|sdet|advisor|sre|devops|mlops)\b|\bengineering\s+head\b",
    re.I,
)
_COMPANY_SUFFIX_RE = re.compile(
    r"\b(pvt|ltd|private|limited|inc|llc|llp|corp|corporation|technologies|technology|solutions|services|consultancy|labs|studio|studios|group|ventures|academy|institute|university|digital|infotech|softech|interactive|software|payroll|agency|sahab|partners?|systems(?!\s+(?:engineering|engineer|advisor|analyst|architect|administrator|developer)))\b|\.(ai|io)\b",
    re.I,
)
PORTAL_LABELS = {
    "linkedin": "LinkedIn",
    "indeed": "Indeed",
    "naukri": "Naukri",
    "lever": "Lever",
    "greenhouse": "Greenhouse",
    "ashby": "Ashby",
    "remotive": "Remotive",
    "remoteok": "RemoteOK",
    "glassdoor": "Glassdoor",
}


def normalize_portal_name(raw: str) -> str:
    s = str(raw or "").strip()
    if not s:
        return "Unknown"
    return PORTAL_LABELS.get(s.lower(), s)


def unswap_title_company(title: str, company: str) -> tuple[str, str]:
    """Fix scraped rows where role title and company name landed in opposite columns."""
    t = str(title or "").strip()
    c = str(company or "").strip()
    if not (t and c):
        return t, c
    c_role = bool(_STRONG_ROLE_RE.search(c))
    t_role = bool(_STRONG_ROLE_RE.search(t))
    c_comp = bool(_COMPANY_SUFFIX_RE.search(c))
    t_comp = bool(_COMPANY_SUFFIX_RE.search(t))
    if c_role and not c_comp and (not t_role or t_comp):
        return c[:120], t[:120]
    return t, c


def source_identity(url):
    url = clean_url(url or '')
    if not url:
        return None
    key, _ = extract_canonical_requisition_id('', url, '', '')
    if key.startswith(('linkedin:', 'naukri:', 'indeed:', 'lever:', 'greenhouse:', 'ashby:')):
        return key
    return url


def normalize_title(title: str) -> str:
    t = (title or "").lower()
    t = re.sub(r'\(.*?\)|\[.*?\]', '', t)
    t = re.sub(r'\|\s*[^|]+', '', t)
    t = re.sub(r'[^a-z0-9]', ' ', t)
    noise = {'urgent', 'hiring', 'only', 'immediate', 'full', 'time', 'part', 'walkin', 'opening', 'job', 'drive'}
    words = [w for w in t.split() if w not in noise]
    return " ".join(words)


def normalize_company(comp: str) -> str:
    c = (comp or "").lower()
    c = re.sub(r'\b(pvt|ltd|private|limited|technologies|solutions|technology|inc|corp|corporation|llc|in india|solutions pvt ltd)\b', '', c)
    c = re.sub(r'[^a-z0-9]', '', c)
    return c.strip()


def normalize_city(loc: str) -> str:
    l = (loc or "").lower()
    if 'remote' in l:
        return 'remote'
    for city in ['hyderabad', 'bengaluru', 'bangalore', 'pune', 'noida', 'gurgaon', 'gurugram', 'mumbai', 'delhi', 'chennai', 'ahmedabad', 'jaipur', 'indore', 'kochi', 'singapore', 'dubai']:
        if city in l:
            if city == 'bangalore': return 'bengaluru'
            if city == 'gurugram': return 'gurgaon'
            return city
    for st, name in [('ts', 'hyderabad'), ('ka', 'bengaluru'), ('mh', 'pune'), ('dl', 'delhi'), ('tn', 'chennai')]:
        if re.search(r'\b' + st + r'\b', l):
            return name
    return re.sub(r'[^a-z0-9]', '', l)[:10]


def vacancy_semantic_key(job: dict) -> tuple:
    c_norm = normalize_company(job.get('company', ''))
    t_norm = normalize_title(job.get('title', ''))
    loc_norm = normalize_city(job.get('location', ''))
    if c_norm and t_norm:
        return (c_norm, t_norm, loc_norm)
    return (source_identity(job.get('job_url')) or job.get('job_id'),)


def unique_vacancies(jobs):
    """
    Two-pass deduplication:
    1. First pass collapses by exact requisition ID (source_identity).
    2. Aggregate copies only when they retain the same source identity.
    Preserves user decisions, shortlist readiness, and aggregates all source URLs.
    """
    # Pass 1: exact URL requisition grouping
    req_groups = {}
    for job in jobs:
        key = source_identity(job.get('job_url')) or job.get('job_id')
        req_groups.setdefault(key, []).append(job)

    pass1_jobs = []
    for copies in req_groups.values():
        stopped = [j for j in copies if j.get('application_status') in {'APPLIED_CONFIRMED','CONFIRMED_SUBMITTED'} or
                   j.get('status') in {'APPLIED_SUCCESSFULLY','REJECTED_BY_USER','ARCHIVED','CANCELLED'} or
                   j.get('decision_status') in {'REJECTED','ARCHIVED','SKIPPED'}]
        choice = (stopped or sorted(copies, key=lambda j:(bool(j.get('shortlist_ready')), len(str(j.get('description') or '')), j.get('updated_at') or ''), reverse=True))[0]
        # Aggregate source URLs
        urls = list(dict.fromkeys([u for j in copies for u in (j.get('source_urls') or [j.get('job_url')]) if u]))
        pass1_jobs.append({**choice, 'source_urls': urls, 'source_copy_count': len(copies), 'source_record_ids': [j.get('job_id') for j in copies if j.get('job_id')]})

    # Distinct requisitions at the same employer can share title and city.
    # Keep them separate unless the source establishes the same application URL.
    sem_groups = {}
    for job in pass1_jobs:
        sem_key = source_identity(job.get('job_url')) or job.get('job_id')
        sem_groups.setdefault(sem_key, []).append(job)

    final_unique = []
    for sem_copies in sem_groups.values():
        stopped = [j for j in sem_copies if j.get('application_status') in {'APPLIED_CONFIRMED','CONFIRMED_SUBMITTED'} or
                   j.get('status') in {'APPLIED_SUCCESSFULLY','REJECTED_BY_USER','ARCHIVED','CANCELLED'} or
                   j.get('decision_status') in {'REJECTED','ARCHIVED','SKIPPED'}]
        choice = (stopped or sorted(sem_copies, key=lambda j:(bool(j.get('shortlist_ready')), len(str(j.get('description') or '')), j.get('updated_at') or ''), reverse=True))[0]
        all_urls = list(dict.fromkeys([u for j in sem_copies for u in (j.get('source_urls') or [j.get('job_url')]) if u]))
        all_ids = list(dict.fromkeys([rid for j in sem_copies for rid in (j.get('source_record_ids') or [j.get('job_id')]) if rid]))
        final_unique.append({
            **choice,
            'source_urls': all_urls,
            'source_copy_count': sum(j.get('source_copy_count', 1) for j in sem_copies),
            'source_record_ids': all_ids
        })

    return final_unique
