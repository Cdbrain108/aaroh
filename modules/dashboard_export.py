"""Export shared evidence-only projections without generating data."""
import hashlib
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit
from modules.dashboard_api import DashboardStore
from modules.evidence_discovery import discovery_projection
from modules.vacancy_contract import employer_assessment
from modules.web_safety import public_job_url

ROOT = Path(__file__).resolve().parents[1]


def _is_real_contact_source(source_url: str, observed_at: str, evidence: str) -> bool:
    if not (source_url and observed_at and evidence):
        return False
    if not public_job_url(source_url):
        return False
    parts = urlsplit(source_url)
    host = (parts.hostname or '').lower()
    if host.endswith('google.com') and parts.path.startswith('/search'):
        return False
    return True


def get_sqlite_contacts(database_path):
    conn = sqlite3.connect(database_path)
    conn.row_factory = sqlite3.Row
    c = conn.cursor()
    c.execute("""
        SELECT company, recruiter_name as name, recruiter_title as role, email,
               source_url, observed_at, source_quote as evidence, email_subject, email_body,
               verification_status
        FROM hr_outreach
        WHERE email IS NOT NULL AND email != ''
    """)
    rows = c.fetchall()
    contacts = []
    for r in rows:
        source_url = r['source_url'] or ''
        observed_at = r['observed_at'] or ''
        evidence = r['evidence'] or ''
        existing_vs = str(r['verification_status'] or '').upper()
        ver_status = (
            'PUBLIC_SOURCE'
            if (existing_vs != 'UNVERIFIED' and _is_real_contact_source(source_url, observed_at, evidence))
            else 'UNVERIFIED'
        )
        contacts.append({
            'company': r['company'],
            'name': r['name'],
            'role': r['role'],
            'email': r['email'],
            'source_url': source_url,
            'observed_at': observed_at,
            'evidence': evidence,
            'email_subject': r['email_subject'],
            'email_body': r['email_body'],
            'verification_status': ver_status
        })
    conn.close()
    return contacts


def build_projection_bundle(database=None, output_dirs=None, output_dir=None):
    from db.database import DB_PATH
    db_file = Path(database or DB_PATH)
    store = DashboardStore(db_file)
    
    if output_dir is not None:
        output_dirs = [output_dir]
    elif isinstance(output_dirs, (str, Path)):
        output_dirs = [output_dirs]
    if output_dirs is None:
        target_dirs = [
            ROOT / 'firebase_deploy/release/data',
            ROOT / 'firebase_deploy/public/data'
        ]
    else:
        target_dirs = [Path(d) for d in output_dirs]

    for target in target_dirs:
        target.mkdir(parents=True, exist_ok=True)

    exported_at = datetime.now(timezone.utc).isoformat()
    generation_id = hashlib.sha256(exported_at.encode()).hexdigest()[:12]

    all_jobs = store.classified_jobs()
    jobs = [j for j in all_jobs if employer_assessment(j)['status'] != 'EXCLUDED']
    overview = store.overview()
    overview['capabilities'] = {'approve': False, 'profile_edit': False, 'discovery_control': False}
    overview['generation_id'] = generation_id
    overview['exported_at'] = exported_at
    overview.pop('staged', None)
    
    discovery = discovery_projection()
    
    # Sourced contacts from SQLite (never promote unverified rows to PUBLIC_SOURCE)
    sqlite_contacts = get_sqlite_contacts(db_file)
    contacts = [c for c in sqlite_contacts if employer_assessment(c)['status'] != 'EXCLUDED']
    
    for contact in contacts:
        matching = [j for j in jobs if j['company'].casefold() == contact['company'].casefold() and j.get('shortlist_ready')]
        contact['hiring_status'] = 'MATCHING_OPENING' if matching else 'UNCONFIRMED'
        contact['jobs'] = [{'job_id': j['job_id'], 'title': j['title'], 'url': j['job_url']} for j in matching]

    contacts = list({(c.get('company', '').casefold(), c.get('email') or c.get('linkedin') or c.get('name')): c
                     for c in [*discovery.get('contacts', []), *contacts]}.values())
    discovery['contacts'] = contacts
    # Keep the notices actually captured by source polling, including their
    # original URLs and observation times. Static examples are not fresh news.

    profile_data = {'requires_connection': True}

    public_fields = {'id','job_id','title','company','location','portal','track','job_url','description',
                     'description_source','lead_only','posted_at','posted_at_precision','date_posted',
                     'created_at','updated_at','availability_status','availability_checked_at','availability_expires_at',
                     'eligibility_status','eligibility_reason','opportunity_type','matched_skills','missing_skills',
                     'assessment','employer','evidence','contract_version','shortlist_ready','review_reasons',
                     'remote_type','visa_sponsorship','fit_score','salary','salary_min','salary_max'}
    
    def clean_evidence(ev, full=False):
        if isinstance(ev, str):
            try: ev = json.loads(ev)
            except Exception: return {}
        if not isinstance(ev, dict): return {}
        v = ev.get('verification')
        if isinstance(v, dict):
            v_keys = ('state', 'identity_verified', 'application_route_verified', 'checked_at', 'expires_at', 'next_retry_at', 'evidence_quote', 'reason', 'url', 'application_url', 'checked_url', 'final_url', 'method') if full else ('state', 'identity_verified', 'application_route_verified', 'checked_at', 'expires_at', 'evidence_quote', 'reason', 'url')
            v_clean = {k: v[k] for k in v_keys if k in v}
        else:
            v_clean = {}
        res = {'verification': v_clean}
        if full and isinstance(ev.get('employer_jd'), dict):
            jd = ev['employer_jd']
            res['employer_jd'] = {k: jd[k] for k in ('source_url', 'captured_at', 'fields', 'quotes') if k in jd}
        for k in ('opportunity_type', 'experience_range', 'quote', 'source_url', 'valid_through', 'employer'):
            if k in ev: res[k] = ev[k]
        return res

    public_jobs = []
    detail_shards = {}
    for job in jobs:
        cleaned = {k: v for k, v in job.items() if k in public_fields}
        full_desc = str(cleaned.get('description') or '')
        detail_record = {
            **{k: v for k, v in cleaned.items() if v is not None and v != ''},
            'description': full_desc,
            'evidence': clean_evidence(cleaned.get('evidence'), full=True),
        }
        jid = str(cleaned.get('job_id') or '')
        if jid:
            prefix = ''.join(ch for ch in jid[:2].lower() if ch.isalnum()) or '00'
            detail_shards.setdefault(prefix, {})[jid] = detail_record

        if len(full_desc) > 1600:
            cleaned['description'] = full_desc[:1600]
            cleaned['description_truncated'] = True
        if 'evidence' in cleaned:
            cleaned['evidence'] = clean_evidence(cleaned['evidence'], full=False)
        if 'review_reasons' in cleaned and isinstance(cleaned['review_reasons'], list):
            cleaned['review_reasons'] = cleaned['review_reasons'][:5]
        if 'assessment' in cleaned and isinstance(cleaned['assessment'], dict):
            a = cleaned['assessment']
            cleaned['assessment'] = {
                'status': a.get('status', 'NEEDS_REVIEW'),
                'summary': a.get('summary', ''),
                'minimum_experience': a.get('minimum_experience'),
                'reasons': a.get('reasons', [])[:5] if isinstance(a.get('reasons'), list) else [],
                'experience_evidence': a.get('experience_evidence', [])[:3] if isinstance(a.get('experience_evidence'), list) else [],
            }
        cleaned['exported_at'] = exported_at
        public_jobs.append({k: v for k, v in cleaned.items() if v is not None and v != ''})

    active_jobs = [j for j in public_jobs if j.get('shortlist_ready') or (j.get('assessment', {}).get('status') or j.get('eligibility_status')) != 'INELIGIBLE']
    ready_cards = [j for j in active_jobs if j.get('shortlist_ready')]
    # A complete small shortlist can render from the first CDN response.
    if len(ready_cards) == overview.get('total') and len(ready_cards) <= 12:
        overview['shortlist_cards'] = ready_cards
    if overview.get('needs_review'):
        review_page = store.jobs(scope='review', page_size=12)
        by_id = {j['job_id']: j for j in active_jobs}
        if all(j['job_id'] in by_id for j in review_page['items']):
            overview['review_page'] = {**review_page, 'items': [by_id[j['job_id']] for j in review_page['items']]}
    excluded_jobs = [j for j in public_jobs if not (j.get('shortlist_ready') or (j.get('assessment', {}).get('status') or j.get('eligibility_status')) != 'INELIGIBLE')]
    excluded_feed = [
        {**j, 'description': str(j.get('description') or '')[:360], 'description_truncated': len(str(j.get('description') or '')) > 360}
        if len(str(j.get('description') or '')) > 360 else j
        for j in excluded_jobs[:500]
    ]
    feed_jobs = active_jobs
    cloud_jobs = (active_jobs + excluded_feed[:200]) if len(public_jobs) > 100 else public_jobs

    from modules.walkin_scout import get_all_walkin_drives, get_walkin_statistics
    walkin_drives = get_all_walkin_drives(db_path=str(db_file))
    walkin_stats = get_walkin_statistics(db_path=str(db_file))

    manifest = {
        'generation_id': generation_id,
        'exported_at': exported_at,
        'counts': {
            'verified': overview.get('verified', 0),
            'needs_review': overview.get('needs_review', 0),
            'excluded': overview.get('excluded', 0),
            'walkins_count': len(walkin_drives),
            'feed_jobs': len(feed_jobs),
            'excluded_feed': len(excluded_feed),
        },
        'detail_shards': sorted(detail_shards.keys()),
    }

    payloads = {
        'jobs': {'items': feed_jobs, 'exported_at': exported_at, 'generation_id': generation_id},
        'excluded_jobs': {'items': excluded_feed, 'exported_at': exported_at, 'generation_id': generation_id},
        'overview': overview,
        'discovery': discovery,
        'sessions': {'items': [], 'requires_connection': True},
        'candidate_profile': profile_data,
        'organizations': store.organizations(),
        'hr_leads': {'items': contacts},
        'walkins': {
            'items': walkin_drives,
            'total': len(walkin_drives),
            'stats': walkin_stats,
            'exported_at': exported_at,
        },
        'manifest': manifest,
    }

    cloud_ids = {j.get('job_id') for j in cloud_jobs if j.get('job_id')}
    detail_map = {}
    for prefix, shard in detail_shards.items():
        for jid, detail in shard.items():
            if not cloud_ids or jid in cloud_ids or len(public_jobs) <= 100:
                detail_map[jid] = detail

    bundle = {
        **payloads,
        'all_public_jobs': cloud_jobs,
        'detail_map': detail_map,
    }

    for target in target_dirs:
        for name, payload in payloads.items():
            temp = target / (name + '.json.tmp')
            temp.write_text(json.dumps(payload, ensure_ascii=False, default=str, separators=(',', ':')), encoding='utf-8')
            temp.replace(target / (name + '.json'))
        details_dir = target / 'details'
        details_dir.mkdir(parents=True, exist_ok=True)
        for prefix, shard in detail_shards.items():
            destination = details_dir / (prefix + '.json')
            content = json.dumps(shard, ensure_ascii=False, default=str, separators=(',', ':')).encode('utf-8')
            if destination.exists() and destination.read_bytes() == content:
                continue
            temp = destination.with_suffix('.json.tmp')
            temp.write_bytes(content)
            temp.replace(destination)

    return jobs, overview, bundle


_LAST_BUNDLE = None


def get_last_bundle():
    global _LAST_BUNDLE
    bundle, _LAST_BUNDLE = _LAST_BUNDLE, None
    return bundle


def sync_jobs(database=None, output_dirs=None, output_dir=None):
    global _LAST_BUNDLE
    jobs, overview, bundle = build_projection_bundle(database=database, output_dirs=output_dirs, output_dir=output_dir)
    _LAST_BUNDLE = bundle
    return jobs, overview


def sync_data():
    return sync_jobs()


def sync_runtime(state, output_dirs=None):
    if output_dirs is None:
        target_dirs = [
            ROOT / 'firebase_deploy/release/data',
            ROOT / 'firebase_deploy/public/data'
        ]
    else:
        target_dirs = [Path(d) for d in output_dirs]

    for target_dir in target_dirs:
        target = target_dir / 'discovery.json'
        if target.is_file():
            payload = json.loads(target.read_text(encoding='utf-8'))
            payload['runtime'] = state
            temp = target.with_suffix('.json.tmp')
            temp.write_text(json.dumps(payload, indent=2, ensure_ascii=False, default=str), encoding='utf-8')
            temp.replace(target)
