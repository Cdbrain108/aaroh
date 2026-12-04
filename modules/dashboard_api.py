"""Read-only dashboard projections. No app/scout imports, migrations or startup work.

Works with the current additive schema and treats missing evidence conservatively.
The production ledger is never modified by this module.
"""
from __future__ import annotations

import asyncio
import csv
import hashlib
import io
import json
import sqlite3
from contextlib import contextmanager
from functools import lru_cache
import time
from datetime import datetime, timezone
from pathlib import Path
from threading import RLock
from typing import Any
from urllib.parse import urlsplit

from fastapi import APIRouter, BackgroundTasks, HTTPException, Query, Request
from fastapi.responses import Response, StreamingResponse
from modules.job_serialization import json_object, string_list

ROOT = Path(__file__).resolve().parents[1]


@lru_cache(maxsize=2048)
def cached_assessment(job_json, profile_json, minute):
    """Invalidate on content/profile changes and every minute for expiry checks."""
    from modules.opportunity_policy import assess_opportunity
    return assess_opportunity(json.loads(job_json), json.loads(profile_json))


def clean(value: Any) -> Any:
    if isinstance(value, str) and value.strip().lower() in {"", "nan", "none", "null", "nat"}:
        return None
    return value


def json_value(value: Any, default: Any) -> Any:
    try:
        return json.loads(value) if isinstance(value, str) else value if value is not None else default
    except (ValueError, TypeError):
        return default


def public_url(value: Any) -> str | None:
    try:
        parts = urlsplit(str(value or ""))
        if parts.scheme in {"http", "https"} and parts.hostname and not parts.username and not parts.password:
            return str(value)
    except ValueError:
        pass
    return None


class DashboardStore:
    def __init__(self, database: Path | str, profile: Path | str | None = None):
        self.database = Path(database)
        self.profile_path = Path(profile) if profile is not None else None
        self._cached_scope = {}
        self._cache_ts = 0
        self._scope_lock = RLock()
        self._assessment_cache = {}
        self._last_db_version = None
        self._last_profile_hash = None
        self._last_policy_hash = None
        self._last_matcher_version = None

    def get_db_version(self):
        try:
            with self.connect() as conn:
                tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                parts = []
                if 'jobs_ledger' in tables:
                    cols = {r[1] for r in conn.execute("PRAGMA table_info(jobs_ledger)")}
                    upd_expr = "MAX(updated_at)" if "updated_at" in cols else "''"
                    st_expr = "TOTAL(LENGTH(COALESCE(status,'')))" if "status" in cols else "0"
                    dec_expr = "TOTAL(LENGTH(COALESCE(decision_status,'')))" if "decision_status" in cols else "0"
                    av_expr = "TOTAL(LENGTH(COALESCE(availability_status,'')))" if "availability_status" in cols else "0"
                    row = conn.execute(f"SELECT MAX(id), COUNT(*), {upd_expr}, {st_expr}, {dec_expr}, {av_expr} FROM jobs_ledger").fetchone()
                    if row:
                        parts.append(f"j:{row[0] or 0}:{row[1] or 0}:{row[2] or ''}:{int(row[3] or 0)}:{int(row[4] or 0)}:{int(row[5] or 0)}")
                if 'walkin_drives' in tables:
                    wrow = conn.execute("SELECT COUNT(*), MAX(updated_at) FROM walkin_drives").fetchone()
                    parts.append(f"w:{wrow[0] or 0}:{wrow[1] or ''}")
                if 'user_decisions' in tables:
                    drow = conn.execute("SELECT COUNT(*), MAX(updated_at) FROM user_decisions").fetchone()
                    parts.append(f"d:{drow[0] or 0}:{drow[1] or ''}")
                if 'application_sessions' in tables:
                    srow = conn.execute("SELECT COUNT(*), MAX(updated_at) FROM application_sessions").fetchone()
                    parts.append(f"s:{srow[0] or 0}:{srow[1] or ''}")
                return '|'.join(parts) or "0:0:"
        except Exception:
            return "0:0:"

    def get_policy_hash(self):
        from modules.vacancy_contract import policy_digest
        return policy_digest()

    @contextmanager
    def connect(self):
        if not self.database.is_file():
            raise HTTPException(503, "The job ledger is not available yet.")
        connection = sqlite3.connect(self.database.resolve().as_uri() + "?mode=ro", uri=True, timeout=30)
        connection.row_factory = sqlite3.Row
        try:
            connection.execute("PRAGMA busy_timeout=30000")
            connection.execute("PRAGMA query_only=ON")
            yield connection
        finally:
            connection.close()

    @staticmethod
    def tables(connection):
        return {r[0] for r in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}

    def projection(self, connection):
        columns = {r[1] for r in connection.execute("PRAGMA table_info(jobs_ledger)")}

        def col(name, fallback="NULL"):
            return f'"{name}"' if name in columns else fallback

        track = f"lower(coalesce({col('track')},'india'))"
        full = (f"length(trim(coalesce(description,''))) >= 200 AND coalesce({col('lead_only', '0')},0)=0 "
                f"AND lower(coalesce({col('description_source')},'')) IN ('jobspy','page_fetch','ats_api','employer_api')")
        availability = f"upper(coalesce({col('availability_status')},'UNKNOWN'))"
        eligibility = f"upper(coalesce({col('eligibility_status')},'NEEDS_REVIEW'))"
        expires = next((c for c in ('availability_expires_at', 'verification_expires_at', 'expires_at') if c in columns), None)
        expiry_check = f"({col(expires)} IS NULL OR datetime({col(expires)}) > datetime('now'))" if expires else "1"
        demo = f"coalesce({col('is_demo', '0')},0)=1 OR job_id LIKE 'test_%' OR job_id LIKE 'demo_%'"
        access = (f"((upper(coalesce({col('visa_sponsorship')},'UNKNOWN')) IN ('YES', 'NOT_NEEDED_REMOTE', 'ELIGIBLE')) OR "
                  f"(coalesce({col('remote_type')},'unknown') IN ('remote_worldwide', 'remote', 'hybrid', 'onsite')))")
        decision = f"upper(coalesce({col('decision_status')},'NONE'))"
        ready = (f"({full}) AND {availability}='OPEN' AND {eligibility}='ELIGIBLE' AND ({expiry_check}) "
                 f"AND {decision} NOT IN ('ARCHIVED','REJECTED','SKIPPED') "
                 f"AND ({track}!='international' OR ({access})) AND NOT ({demo})")
        return ("SELECT *, CASE lower(portal) WHEN 'linkedin' THEN 'LinkedIn' WHEN 'naukri' THEN 'Naukri' "
                "WHEN 'indeed' THEN 'Indeed' WHEN 'glassdoor' THEN 'Glassdoor' WHEN 'google' THEN 'Google Jobs' "
                "WHEN 'lever' THEN 'Lever' WHEN 'greenhouse' THEN 'Greenhouse' WHEN 'ashby' THEN 'Ashby' "
                "ELSE coalesce(portal,'Unknown') END AS portal_label, "
                f"({full}) AS full_description, ({ready}) AS shortlist_ready, ({demo}) AS demo_record, "
                f"{track} AS track_label, {availability} AS availability_label, {eligibility} AS eligibility_label "
                "FROM jobs_ledger")

    @staticmethod
    def job(row):
        data = {k: clean(v) for k, v in dict(row).items()}
        data['portal'] = data.pop('portal_label', data.get('portal') or 'Unknown')
        data['track'] = data.pop('track_label', data.get('track') or 'india')
        data['availability_status'] = data.pop('availability_label', 'UNKNOWN')
        data['eligibility_status'] = data.pop('eligibility_label', 'NEEDS_REVIEW')
        for key in ('full_description', 'shortlist_ready', 'demo_record'):
            data[key] = bool(data.get(key))
        data['job_url'] = public_url(data.get('job_url'))
        for key in ('matching_projects', 'missing_skills', 'source_urls', 'matched_skills'):
            data[key] = string_list(data.get(key), comma_separated=key != 'source_urls')
        data['source_urls'] = [u for u in data['source_urls'] if public_url(u)] if isinstance(data['source_urls'], list) else []
        data['fit_score'] = data.get('selection_score')
        data['explanation'] = json_object(data.get('score_explanation'))
        reasons = []
        if not data['full_description']:
            reasons.append('Full job description has not been verified.')
        if data['eligibility_status'] != 'ELIGIBLE':
            reasons.append('Eligibility needs review.' if data['eligibility_status'] != 'INELIGIBLE' else 'Recorded requirements do not match your eligibility.')
        if data['availability_status'] != 'OPEN':
            reasons.append('Availability: ' + data['availability_status'].lower().replace('_', ' ') + '.')
        if not data['shortlist_ready'] and not reasons:
            reasons.append('A current availability check or access evidence is still needed.')
        data['review_reasons'] = reasons
        return data

    def assessed_job(self, row, profile=None, *, profile_hash: str | None = None, policy_hash: str | None = None):
        import hashlib
        from modules.candidate import load_candidate_profile
        from modules.opportunity_policy import POLICY_VERSION
        from modules.vacancy_contract import posting_fingerprint
        data = self.job(row)
        profile = profile if profile is not None else self.profile() if self.profile_path else load_candidate_profile()
        fields = ('job_id','title','company','description','job_url','location','country','track','experience_range_raw',
                  'lead_only','availability_status','availability_expires_at')
        policy_job = {key:data.get(key) for key in fields}
        evidence = json_object(data.get('evidence'))
        from modules.vacancy_contract import content_digest
        jd = json_object(evidence.get('employer_jd'))
        if jd and jd.get('content_hash') != content_digest(data.get('description')):
            evidence = {k: v for k, v in evidence.items() if k != 'employer_jd'}
            data['evidence'] = evidence
        stored_assessment = evidence.get('assessment') if isinstance(evidence, dict) else None
        policy_job['evidence'] = {key:evidence.get(key) for key in ('opportunity_type','legacy_curated','valid_through','experience_range') if evidence.get(key) is not None}

        if profile_hash is None:
            profile_hash = hashlib.sha256(json.dumps(profile, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]
        content_hash = posting_fingerprint({**policy_job, 'evidence': policy_job['evidence']})
        if policy_hash is None:
            policy_hash = self.get_policy_hash()

        stored_prof = stored_assessment.get('profile_hash') if isinstance(stored_assessment, dict) else None
        stored_cont = stored_assessment.get('content_hash') if isinstance(stored_assessment, dict) else None
        stored_pol = stored_assessment.get('policy_hash') if isinstance(stored_assessment, dict) else None
        stored_ver = stored_assessment.get('matcher_version') if isinstance(stored_assessment, dict) else None

        # Any missing or mismatched fingerprint requires recomputation; legacy assessments cannot survive profile/policy changes.
        is_fresh = (isinstance(stored_assessment, dict)
                    and stored_prof == profile_hash
                    and stored_cont == content_hash
                    and stored_pol == policy_hash
                    and stored_ver == POLICY_VERSION
                    and 'status' in stored_assessment)
        if is_fresh:
            assessment = stored_assessment
        else:
            cache_key = (data.get('job_id'), content_hash, profile_hash, policy_hash, POLICY_VERSION)
            if cache_key in self._assessment_cache:
                assessment = self._assessment_cache[cache_key]
            else:
                from modules.opportunity_policy import assess_opportunity
                assessment = assess_opportunity(policy_job, profile)
                assessment['profile_hash'] = profile_hash
                assessment['content_hash'] = content_hash
                assessment['policy_hash'] = policy_hash
                assessment['matcher_version'] = POLICY_VERSION
                self._assessment_cache[cache_key] = assessment
        computed = {
            'assessment': assessment,
            'eligibility_status': assessment['status'],
            'eligibility_reason': assessment['summary'],
            'matched_skills': assessment['matched_skills'],
            'missing_skills': assessment['required_skill_gaps'],
            'opportunity_type': assessment['opportunity_type'],
            'remote_type': assessment['access']['remote_type'],
            'visa_sponsorship': assessment['access']['visa_sponsorship'],
            'visa_evidence': assessment['access']['quote'],
            'review_reasons': assessment['reasons']
        }
        from modules.vacancy_contract import readiness, utc_time
        orig_avail = str(data.get('availability_status') or '').upper()
        ready_data = readiness(data, assessment)
        computed.update(ready_data)
        if orig_avail in {'CLOSED', 'ARCHIVED_CLOSED'}:
            computed.update(availability_status='CLOSED', shortlist_ready=False)
        expires_at = data.get('availability_expires_at') or (evidence.get('verification', {}).get('expires_at') if isinstance(evidence, dict) else None)
        if expires_at:
            exp_dt = utc_time(expires_at)
            if exp_dt and exp_dt <= datetime.now(timezone.utc):
                computed['shortlist_ready'] = False
                if computed.get('availability_status') == 'OPEN':
                    computed['availability_status'] = 'EXPIRED'
        computed['fit_score'] = data.get('selection_score') or 0
        data.update(computed)
        return data

    def _apply_expiry_at_read(self, jobs: list[dict]) -> list[dict]:
        from modules.vacancy_contract import utc_time
        now_dt = datetime.now(timezone.utc)
        out = []
        for item in jobs:
            if item.get('availability_status') == 'OPEN':
                expires_at = item.get('availability_expires_at') or (json_object(item.get('evidence')).get('verification', {}).get('expires_at'))
                if expires_at:
                    exp_dt = utc_time(expires_at)
                    if exp_dt and exp_dt <= now_dt:
                        item = {**item, 'shortlist_ready': False, 'availability_status': 'EXPIRED'}
            out.append(item)
        return out

    def fast_scoped_jobs(self, scope='shortlist'):
        with self._scope_lock:
            return self._load_scope(scope)

    def _load_scope(self, scope):
        now = time.time()
        import hashlib
        from modules.candidate import load_candidate_profile
        from modules.opportunity_policy import POLICY_VERSION
        from modules.vacancy_contract import is_user_stopped
        profile = self.profile() if self.profile_path else load_candidate_profile()
        profile_hash = hashlib.sha256(json.dumps(profile, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]
        policy_hash = self.get_policy_hash()
        db_version = self.get_db_version()

        cache_valid = (
            (now - self._cache_ts) < 60.0
            and self._last_db_version == db_version
            and self._last_profile_hash == profile_hash
            and self._last_policy_hash == policy_hash
            and self._last_matcher_version == POLICY_VERSION
            and scope in self._cached_scope
        )
        if cache_valid:
            items = self._apply_expiry_at_read(self._cached_scope[scope])
            if scope == 'shortlist':
                items = [j for j in items if j.get('shortlist_ready') and not is_user_stopped(j)]
            if scope == 'verified_forms':
                items = [j for j in items if j['availability_status'] == 'OPEN' and not is_user_stopped(j)]
            return items

        with self.connect() as connection:
            tables = self.tables(connection)
            decisions_by_id = {}
            if 'user_decisions' in tables:
                for drow in connection.execute("SELECT job_id, decision, application_status FROM user_decisions").fetchall():
                    decisions_by_id[drow['job_id']] = dict(drow)
            rows = connection.execute(f"WITH jobs AS ({self.projection(connection)}) SELECT * FROM jobs WHERE demo_record=0 ORDER BY id DESC")
            from modules.vacancy_identity import unique_vacancies
            assessed = []
            for row in rows:
                item = self.assessed_job(row, profile, profile_hash=profile_hash, policy_hash=policy_hash)
                dec = decisions_by_id.get(item.get('job_id'))
                if dec:
                    item['decision_status'] = dec['decision']
                    if dec['decision'] in {'APPLIED', 'DISMISSED', 'ARCHIVED', 'REJECTED', 'SKIPPED'}:
                        item['shortlist_ready'] = False
                        if item.get('status') not in {'APPLIED_SUCCESSFULLY', 'CONFIRMED_SUBMITTED', 'APPLIED_CONFIRMED'}:
                            item['status'] = dec['decision']
                        if dec.get('application_status') and item.get('application_status') not in {'APPLIED_CONFIRMED', 'CONFIRMED_SUBMITTED'}:
                            item['application_status'] = dec['application_status']
                assessed.append(item)
        all_jobs = unique_vacancies(assessed)
        self._cached_scope['audit'] = all_jobs
        is_applied = lambda j: (
            j.get('status') in {'APPLIED', 'APPLIED_SUCCESSFULLY', 'APPLIED_CONFIRMED', 'CONFIRMED_SUBMITTED'}
            or j.get('decision_status') == 'APPLIED'
            or j.get('application_status') in {'APPLIED_CONFIRMED', 'CONFIRMED_SUBMITTED', 'SELF_REPORTED'}
        )
        is_dismissed = lambda j: (
            j.get('status') in {'ARCHIVED', 'ARCHIVED_CLOSED', 'DISMISSED', 'REJECTED', 'REJECTED_BY_USER', 'SKIPPED', 'CANCELLED'}
            or j.get('decision_status') in {'ARCHIVED', 'DISMISSED', 'REJECTED', 'SKIPPED'}
        )
        self._cached_scope['shortlist'] = [j for j in all_jobs if j['shortlist_ready'] and not is_applied(j) and not is_dismissed(j)]
        self._cached_scope['review'] = [j for j in all_jobs if not j['shortlist_ready'] and j['eligibility_status'] != 'INELIGIBLE' and j['availability_status'] != 'CLOSED' and not is_applied(j) and not is_dismissed(j)]
        self._cached_scope['verified_forms'] = [j for j in self._cached_scope['shortlist'] + self._cached_scope['review']
                                                if j['availability_status'] == 'OPEN' and not is_user_stopped(j)]
        self._cached_scope['excluded'] = [j for j in all_jobs if (j['eligibility_status'] == 'INELIGIBLE' or j['availability_status'] == 'CLOSED' or is_dismissed(j)) and not is_applied(j)]
        self._cached_scope['eligible'] = [j for j in all_jobs if j['eligibility_status'] == 'ELIGIBLE' and j['availability_status'] != 'CLOSED' and not is_applied(j) and not is_dismissed(j)]
        self._cached_scope['applied'] = [j for j in all_jobs if is_applied(j)]
        self._cached_scope['all'] = self._cached_scope['eligible']
        self._last_db_version = db_version
        self._last_profile_hash = profile_hash
        self._last_policy_hash = policy_hash
        self._last_matcher_version = POLICY_VERSION
        self._cache_ts = time.time()
        return list(self._cached_scope.get(scope, all_jobs))

    def classified_jobs(self):
        return self.fast_scoped_jobs('audit')

    def jobs(self, *, page=1, page_size=12, q='', portal='', track='', scope='shortlist', sort='recent', ids='', remote='', visa='', kind=''):
        import re
        if scope in {'shortlist', 'review', 'verified_forms', 'excluded', 'eligible', 'all'}:
            items = list(self.fast_scoped_jobs(scope))
        else:
            items = list(self.classified_jobs())

        if scope == 'saved':
            selected = set(ids.split(','))
            items = [j for j in items if j['job_id'] in selected]

        if q.strip():
            tokens = q.lower().split()[:8]
            aliases = {'bangalore': ['bangalore', 'bengaluru'], 'bengaluru': ['bangalore', 'bengaluru'], 'genai': ['genai', 'generative ai']}
            items = [j for j in items if all(any(v in ' '.join(str(j.get(k) or '') for k in ['title','company','description','location','portal','job_id']).lower() for v in aliases.get(t, [t])) for t in tokens)]
        if portal: items = [j for j in items if str(j['portal']).lower() == portal.lower()]
        if track == 'fde': items = [j for j in items if re.search(r'forward[ -]deployed|\bfde\b|solutions engineer', j.get('title') or '', re.I)]
        elif track == 'international': items = [j for j in items if j.get('track') == 'international' or j['remote_type'] == 'remote_worldwide' or j['visa_sponsorship'] == 'YES']
        elif track == 'india':
            from modules.opportunity_policy import INDIA
            items = [j for j in items if INDIA.search(j.get('location') or '') or j['remote_type'] == 'remote_india']
        if remote == 'any_remote': items = [j for j in items if j['remote_type'] in {'remote_worldwide','remote_india'}]
        elif remote: items = [j for j in items if j['remote_type'] == remote]
        if visa: items = [j for j in items if j['visa_sponsorship'] == visa]
        if kind:
            kinds = {'research_any': {'research','fellowship'}, 'government_any': {'government','project'}}.get(kind, {kind})
            items = [j for j in items if j['opportunity_type'] in kinds]
        if sort == 'fit': items.sort(key=lambda j: (j['fit_score'], j.get('id') or 0), reverse=True)
        elif sort == 'company': items.sort(key=lambda j: str(j.get('company') or '').lower())
        else:
            from modules.vacancy_contract import utc_time
            def timestamp(j):
                field = j.get('created_at') if sort == 'discovered' else j.get('posted_at') or j.get('date_posted') or j.get('created_at') or j.get('updated_at')
                value = utc_time(field)
                return value.timestamp() if value and value <= datetime.now(timezone.utc) else 0
            items.sort(key=lambda j: (timestamp(j), j.get('id') or 0), reverse=True)
            if sort == 'diverse':
                groups = {}
                for item in items:
                    groups.setdefault(str(item.get('company') or '').casefold(), []).append(item)
                items = [group[index] for index in range(max((len(g) for g in groups.values()), default=0)) for group in groups.values() if index < len(group)]
        total = len(items)
        return {'items': items[(page-1)*page_size:page*page_size], 'total': total, 'page': page,
                'page_size': page_size, 'pages': max(1, (total+page_size-1)//page_size)}

    def overview(self):
        from collections import Counter
        import re
        from modules.walkin_scout import get_walkin_statistics
        # Count all tabs from one ledger read even while discovery is inserting jobs.
        with self._scope_lock:
            jobs = self._load_scope('audit')
            scopes = self._cached_scope.copy()
        ready = [j for j in self._apply_expiry_at_read(scopes['shortlist']) if j['shortlist_ready']]
        verified_forms = sum(j['availability_status'] == 'OPEN' for j in self._apply_expiry_at_read(scopes['verified_forms']))
        review, excluded, applied = scopes['review'], scopes['excluded'], scopes['applied']
        active = [j for j in jobs if j['availability_status'] != 'CLOSED']
        matches = scopes['eligible']
        portals = [{'name': name, 'count': count} for name, count in Counter(j['portal'] for j in active).most_common()]
        ver = len(ready)
        walkin_stats = get_walkin_statistics(db_path=str(self.database))
        w_total = walkin_stats.get('total_drives', 0)
        res = {
            'total': ver,
            'profile_matches': len(matches),
            'discovered': len(jobs),
            'verified': ver,
            'verified_forms': verified_forms,
            'needs_review': len(review),
            'excluded': len(excluded),
            'applied_count': len(applied),
            'walkins_count': w_total,
            'fde_count': sum(bool(re.search(r'forward[ -]deployed|\bfde\b|solutions engineer', j['title'] or '', re.I)) for j in matches),
            'international_count': sum(j.get('track') == 'international' or j.get('remote_type') == 'remote_worldwide' for j in matches),
            'kinds': dict(Counter(j['opportunity_type'] for j in ready)),
            'staged': 0,
            'portals': portals,
            'updated_at': max((j.get('updated_at') or j.get('created_at') or '' for j in jobs), default=None),
            'capabilities': {'approve': True, 'profile_edit': True, 'discovery_control': True}
        }
        return res

    def organizations(self):
        from modules.vacancy_contract import employer_assessment, employer_key
        groups = {}
        for job in self.fast_scoped_jobs('shortlist') + self.fast_scoped_jobs('review'):
            if employer_assessment(job)['status'] == 'EXCLUDED':
                continue
            minimum = job['assessment'].get('minimum_experience')
            if minimum is None or minimum > 1:
                continue
            key = employer_key(job.get('company'))
            if not key:
                continue
            group = groups.setdefault(key, {'name':job['company'], 'verified_vacancies':0, 'record_count':0,
                                           'last_seen_at':None, 'status':'Employer lead', 'source_urls':[], 'postings':[]})
            group['record_count'] += 1
            group['postings'].append({'job_id': job['job_id'], 'title': job['title']})
            group['verified_vacancies'] += int(job['shortlist_ready'])
            group['last_seen_at'] = max(group['last_seen_at'] or '', job.get('updated_at') or '') or None
            capture = json_object(json_object(job.get('evidence')).get('employer_jd'))
            source = public_url(capture.get('source_url')) or job.get('job_url')
            if source and source not in group['source_urls']:
                group['source_urls'].append(source)
        return {'items': sorted(groups.values(), key=lambda x: (-x['verified_vacancies'],x['name'].casefold()))}

    def sources(self):
        with self.connect() as connection:
            if 'source_run_reports' not in self.tables(connection):
                return {'items': []}
            rows = connection.execute('SELECT * FROM source_run_reports WHERE id IN '
                                      '(SELECT max(id) FROM source_run_reports GROUP BY source,machine) ORDER BY source,machine').fetchall()
            items = []
            for row in rows:
                data = dict(row)
                # Report transport errors as errors, never infer a site/IP block.
                data['state'] = 'BLOCKED' if data.get('blocked') else 'ERROR' if data.get('error_text') or data.get('http_errors_count') else 'WORKS' if data.get('rows_returned') else 'EMPTY'
                data['query'] = json_value(data.pop('query_json', '{}'), {})
                items.append(data)
            return {'items': items}

    def sessions(self, session_id=None):
        with self.connect() as connection:
            if 'application_sessions' not in self.tables(connection):
                return {'items': []}
            where, params = (' WHERE s.session_id=?', [session_id]) if session_id else ('', [])
            rows = connection.execute('SELECT s.*,j.title,j.company FROM application_sessions s '
                                      'LEFT JOIN jobs_ledger j ON j.job_id=s.job_id' + where + ' ORDER BY s.id DESC LIMIT 100', params).fetchall()
            items = []
            for row in rows:
                data = dict(row)
                data['events'] = json_value(data.pop('event_log', '[]'), [])
                items.append(data)
            return {'items': items}

    def profile(self):
        if not self.profile_path or not self.profile_path.is_file():
            return {}
        try:
            return json.loads(self.profile_path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            raise HTTPException(503, 'Your profile could not be read.')


def create_dashboard_router(store: DashboardStore | None = None, *, personal_prefill=False):
    from db.database import DB_PATH
    from modules.candidate import PROFILE_PATH
    store = store or DashboardStore(Path(DB_PATH), PROFILE_PATH)
    router = APIRouter(prefix='/api/dashboard', tags=['Aaroh dashboard'])
    _cached_discovery = None
    _cached_discovery_ts = 0

    @router.get('/overview')
    def overview():
        data = store.overview()
        automatic_lever = False
        if personal_prefill:
            from modules.lever_application import submission_enabled
            automatic_lever = submission_enabled()
        return {**data, 'capabilities': {**data['capabilities'], 'personal_prefill': personal_prefill,
                                         'automatic_lever': automatic_lever}}

    if personal_prefill:
        @router.get('/personal-job')
        def personal_job(job_id: str = Query(min_length=1, max_length=256),
                         source: str = Query(min_length=1, max_length=4096)):
            from modules.web_safety import public_job_url
            if not public_job_url(source):
                raise HTTPException(400, 'A public posting URL is required.')
            # Resolve only records already known to this PC. VM and PC IDs can differ.
            with store.connect() as db:
                row = db.execute(f'WITH jobs AS ({store.projection(db)}) SELECT * FROM jobs '
                                 'WHERE job_url=? AND demo_record=0 ORDER BY (job_id=?) DESC, id DESC LIMIT 1',
                                 [source, job_id]).fetchone()
                if row is None:
                    raise HTTPException(404, 'This posting has not reached the private workspace yet.')
                return store.assessed_job(row)

        @router.post('/jobs/{job_id}/auto-apply')
        @router.post('/jobs/{job_id}/prefill')
        def prefill_job(job_id: str, request: Request):
            if (not request.client or request.client.host not in {'127.0.0.1', '::1', 'testclient'}
                    or request.url.hostname not in {'localhost', '127.0.0.1', '::1', 'testserver'}):
                raise HTTPException(403, 'Open the private dashboard on your PC to fill a form.')
            from modules.form_prefill import check_and_prefill, submit_selected_lever
            import os
            try:
                # The server thread and Chrome subprocess need their own Windows event loop.
                with asyncio.Runner(loop_factory=asyncio.ProactorEventLoop if os.name == 'nt' else None) as runner:
                    action = submit_selected_lever if request.url.path.endswith('/auto-apply') else check_and_prefill
                    return runner.run(action(job_id))
            except LookupError as error:
                raise HTTPException(404, str(error)) from error
            except ValueError as error:
                raise HTTPException(409, str(error)) from error

    @router.get('/discovery')
    def discovery():
        nonlocal _cached_discovery, _cached_discovery_ts
        now = time.time()
        if _cached_discovery and (now - _cached_discovery_ts) < 10.0:
            return _cached_discovery
        from modules.evidence_discovery import discovery_projection
        data = discovery_projection()
        eligible = store.fast_scoped_jobs('shortlist')
        company_map = {}
        for j in eligible:
            co = str(j.get('company','')).casefold()
            company_map.setdefault(co, []).append(j)
        for contact in data.get('contacts', []):
            co = str(contact.get('company','')).casefold()
            matching = company_map.get(co, [])
            contact['jobs'] = [{'job_id':j['job_id'],'title':j['title'],'url':j['job_url']} for j in matching]
            contact['hiring_status'] = 'MATCHING_OPENING' if matching else 'UNCONFIRMED'
        _cached_discovery = data
        _cached_discovery_ts = now
        return data

    @router.post('/discovery/refresh')
    async def refresh_discovery(background: BackgroundTasks):
        from modules.scout_service import run_cycle
        background.add_task(run_cycle, force=True)
        return {'status': 'requested', 'message': 'Discovery runs in the background. Activity shows its actual progress.'}

    @router.get('/walkins')
    def walkins(city: str = '', q: str = '', verified_only: bool = False):
        from modules.walkin_scout import get_all_walkin_drives, get_walkin_statistics
        items = get_all_walkin_drives(city=city, query=q, verified_only=verified_only, db_path=str(store.database))
        return {'items': items, 'total': len(items), 'stats': get_walkin_statistics(db_path=str(store.database))}

    @router.post('/walkins/refresh')
    async def refresh_walkins(background: BackgroundTasks):
        from modules.scout_service import run_cycle
        background.add_task(run_cycle, force=True)
        return {'status': 'requested', 'message': 'Walk-in discovery requested. Check source progress for the result.'}

    @router.get('/jobs')
    def jobs(page: int = Query(1, ge=1, le=100000), page_size: int = Query(12, ge=1, le=48),
             q: str = Query('', max_length=200), portal: str = '', track: str = '',
             scope: str = 'shortlist', sort: str = 'recent', ids: str = Query('', max_length=13000),
             remote: str = '', visa: str = '', kind: str = ''):
        return store.jobs(page=page, page_size=page_size, q=q, portal=portal, track=track, scope=scope,
                          sort=sort, ids=ids, remote=remote, visa=visa, kind=kind)

    @router.get('/jobs/{job_id}')
    def job(job_id: str):
        with store.connect() as connection:
            row = connection.execute(f'WITH jobs AS ({store.projection(connection)}) SELECT * FROM jobs WHERE job_id=?', [job_id]).fetchone()
            if not row:
                raise HTTPException(404, 'This opportunity could not be found.')
            return store.assessed_job(row)

    @router.get('/sources')
    def sources():
        return store.sources()

    @router.get('/profile')
    def profile():
        return store.profile()

    @router.get('/sessions')
    def sessions():
        return store.sessions()

    @router.get('/sessions/{session_id}/events')
    async def session_events(session_id: str, request: Request):
        if not store.sessions(session_id)['items']:
            raise HTTPException(404, 'Application session not found.')

        async def stream():
            previous = None
            while not await request.is_disconnected():
                payload = await asyncio.to_thread(store.sessions, session_id)
                data = json.dumps(payload, ensure_ascii=False)
                event_id = hashlib.sha256(data.encode()).hexdigest()[:20]
                if event_id != previous:
                    yield f'id: {event_id}\nevent: session\ndata: {data}\n\n'
                    previous = event_id
                else:
                    yield ': heartbeat\n\n'
                await asyncio.sleep(3)

        return StreamingResponse(stream(), media_type='text/event-stream', headers={'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no'})

    @router.get('/organizations')
    def organizations():
        return store.organizations()

    @router.post('/jobs/{job_id}/approve')
    def approve_job(job_id: str):
        from db.database import enqueue_application_session, update_job_status
        with store.connect() as con:
            row = con.execute("SELECT job_id, title, company FROM jobs_ledger WHERE job_id = ?", [job_id]).fetchone()
            if not row:
                raise HTTPException(404, "Opportunity not found.")
        try:
            sess = enqueue_application_session(job_id)
        except ValueError as error:
            raise HTTPException(409, str(error))
        return {"status": "success", "message": f"Job {job_id} approved and queued for Chrome staging!", "session": sess}

    @router.post('/sessions/enqueue/{job_id}')
    def enqueue_job(job_id: str):
        return approve_job(job_id)

    @router.post('/jobs/{job_id}/apply_live')
    def apply_job_live(job_id: str):
        return approve_job(job_id)

    @router.post('/jobs/apply_url_live')
    def apply_url_live(payload: dict):
        url = payload.get('url','')
        with store.connect() as con:
            row=con.execute('SELECT job_id FROM jobs_ledger WHERE job_url=?',[url]).fetchone()
        if not row:
            raise HTTPException(409,'The source must be discovered and verified before approval.')
        return approve_job(row['job_id'])

    @router.post('/jobs/{job_id}/applied')
    def mark_applied(job_id: str, payload: dict = None):
        from db.database import record_user_decision
        with store.connect() as con:
            row = con.execute('SELECT job_id, title, company, portal, job_url FROM jobs_ledger WHERE job_id = ?', [job_id]).fetchone()
            if not row:
                raise HTTPException(404, 'Opportunity not found.')
        dec = record_user_decision(
            job_id,
            'APPLIED',
            title=row['title'],
            company=row['company'],
            portal=row['portal'],
            job_url=row['job_url'],
            source='user_self_report',
        )
        store._cached_scope.clear()
        store._overview_cache = None
        store._cache_ts = 0
        store._overview_ts = 0
        return {'status': 'success', 'message': f'Job {job_id} marked as applied.', 'job_id': job_id, 'record': dec}

    @router.post('/jobs/{job_id}/dismiss')
    def mark_dismissed(job_id: str, payload: dict = None):
        from db.database import record_user_decision
        with store.connect() as con:
            row = con.execute('SELECT job_id, title, company, portal, job_url FROM jobs_ledger WHERE job_id = ?', [job_id]).fetchone()
            if not row:
                raise HTTPException(404, 'Opportunity not found.')
        dec = record_user_decision(
            job_id,
            'DISMISSED',
            title=row['title'],
            company=row['company'],
            portal=row['portal'],
            job_url=row['job_url'],
            source='user_self_report',
        )
        store._cached_scope.clear()
        store._overview_cache = None
        store._cache_ts = 0
        store._overview_ts = 0
        return {'status': 'success', 'message': f'Job {job_id} dismissed.', 'job_id': job_id, 'record': dec}

    @router.post('/jobs/{job_id}/undo')
    def mark_undo(job_id: str, payload: dict = None):
        from db.database import record_user_decision
        with store.connect() as con:
            row = con.execute('SELECT job_id, title, company FROM jobs_ledger WHERE job_id = ?', [job_id]).fetchone()
            if not row:
                raise HTTPException(404, 'Opportunity not found.')
        dec = record_user_decision(job_id, 'NONE', source='user_self_report')
        store._cached_scope.clear()
        store._overview_cache = None
        store._cache_ts = 0
        store._overview_ts = 0
        return {
            'status': 'success',
            'message': f'Job {job_id} restored.',
            'job_id': job_id,
            'restored_status': (dec or {}).get('restored_status', 'NEEDS_REVIEW'),
            'record': dec,
        }

    @router.get('/user/decisions')
    def get_user_decisions():
        from db.database import get_user_decisions_list
        decisions = get_user_decisions_list()
        return {'decisions': decisions, 'total': len(decisions)}

    @router.post('/user/decisions/sync')
    def sync_user_decisions(payload: dict):
        from db.database import record_user_decision, get_user_decisions_list
        items = payload.get('decisions') or []
        if not isinstance(items, list):
            raise HTTPException(400, 'Expected a decisions list.')
        applied = []
        for item in items[:200]:
            if not isinstance(item, dict) or not item.get('job_id'):
                continue
            dec = record_user_decision(
                str(item['job_id']),
                str(item.get('decision') or 'NONE'),
                title=item.get('title'),
                company=item.get('company'),
                portal=item.get('portal'),
                job_url=item.get('job_url'),
                updated_at=item.get('updated_at'),
                source='user_outbox_sync',
            )
            if dec:
                applied.append(dec)
        store._cached_scope.clear()
        store._overview_cache = None
        store._cache_ts = 0
        store._overview_ts = 0
        return {'status': 'success', 'synced': len(applied), 'decisions': get_user_decisions_list()}

    @router.post('/worker/claim')
    def worker_claim(payload: dict):
        from db.database import claim_next_application_session, get_job_by_id
        worker=str(payload.get('worker_id','')).strip()
        if not worker or len(worker)>100:
            raise HTTPException(422,'A worker identity is required.')
        session=claim_next_application_session(worker)
        return {'session':session,'job':get_job_by_id(session['job_id']) if session else None}

    @router.post('/worker/sessions/{session_id}')
    def worker_update(session_id: str, payload: dict):
        from db.database import SessionLocal, ApplicationSession, update_application_session_status, heartbeat_application_session
        allowed={'IN_PROGRESS','STAGED','NEEDS_INPUT','NEEDS_LOGIN','NEEDS_REAPPROVAL','CONFIRMED_SUBMITTED','FAILED'}
        with SessionLocal() as db:
            session=db.query(ApplicationSession).filter_by(session_id=session_id).first()
            if not session or session.worker_id!=payload.get('worker_id'):
                raise HTTPException(409,'The session is not claimed by this worker.')
            if session.status=='CANCELLED':
                return {'status':'CANCELLED'}
            if payload.get('control_ack') and session.control_action == payload['control_ack']:
                session.control_action=None;db.commit()
        heartbeat_application_session(session_id,payload['worker_id'])
        status=payload.get('status')
        if status not in allowed:
            raise HTTPException(422,'Invalid worker state.')
        try:
            return update_application_session_status(session_id,status,payload.get('evidence') or {}, worker_id=payload['worker_id'])
        except ValueError as error:
            raise HTTPException(409,str(error))

    @router.post('/sessions/{session_id}/cancel')
    def cancel(session_id: str):
        from db.database import cancel_application_session
        try:
            return cancel_application_session(session_id)
        except ValueError as error:
            raise HTTPException(409, str(error))

    @router.post('/sessions/{session_id}/resume')
    def resume(session_id: str):
        from db.database import SessionLocal, ApplicationSession, get_job_by_id
        from modules.vacancy_contract import readiness
        with SessionLocal() as db:
            session=db.query(ApplicationSession).filter_by(session_id=session_id).first()
            if not session or session.status not in {'IN_PROGRESS','NEEDS_INPUT','NEEDS_LOGIN','NEEDS_REAPPROVAL','STAGED'}:
                raise HTTPException(409,'This session is not paused.')
            if session.approved_by == 'candidate_prefill':
                raise HTTPException(409, 'Click Autofill in Chrome again on this job to continue.')
            if session.worker_heartbeat_at and (datetime.now(timezone.utc).replace(tzinfo=None)-session.worker_heartbeat_at).total_seconds()<90:
                from modules.application_approval import approval_matches
                if not approval_matches(session.to_dict(), get_job_by_id(session.job_id)):
                    raise HTTPException(409,'Profile, resume or posting changed. Cancel this session and approve the updated vacancy.')
                import uuid
                session.control_action='RESUME:'+uuid.uuid4().hex[:12];db.commit()
                return {'status':'RESUME_REQUESTED','session_id':session_id}
            if not readiness(get_job_by_id(session.job_id))['shortlist_ready']:
                raise HTTPException(409,'Recheck the posting before resuming.')
            from modules.application_approval import approval_snapshot
            for key, value in approval_snapshot(get_job_by_id(session.job_id)).items():
                setattr(session,key,value)
            session.status='QUEUED';session.worker_id=None;session.lease_expires_at=None;db.commit()
            return {'status':'QUEUED','session_id':session_id}

    @router.post('/sessions/{session_id}/pause')
    def pause(session_id: str):
        from db.database import SessionLocal, ApplicationSession
        with SessionLocal() as db:
            session=db.query(ApplicationSession).filter_by(session_id=session_id).first()
            if not session or session.status not in {'CLAIMED','IN_PROGRESS','STAGED','NEEDS_INPUT'}:
                raise HTTPException(409,'This session is not running.')
            import uuid
            session.control_action='PAUSE:'+uuid.uuid4().hex[:12];db.commit()
            return {'status':'PAUSE_REQUESTED','session_id':session_id}

    @router.get('/settings')
    def get_discovery_settings():
        from modules.discovery_settings import load_discovery_settings
        return load_discovery_settings().model_dump()

    @router.post('/settings')
    def update_discovery_settings(payload: dict):
        from modules.discovery_settings import save_discovery_settings
        try:
            settings = save_discovery_settings(payload)
            return {"status": "success", "settings": settings.model_dump()}
        except Exception as e:
            raise HTTPException(400, str(e))

    @router.get('/export')
    def export(q: str = '', portal: str = '', track: str = '', scope: str = 'shortlist', remote: str = '', visa: str = ''):
        # Bounded export with formula-injection protection for spreadsheet clients.
        result = store.jobs(page_size=5000, q=q[:200], portal=portal, track=track, scope=scope, remote=remote, visa=visa)
        output = io.StringIO()
        fields = ['title', 'company', 'location', 'portal', 'job_url', 'availability_status', 'eligibility_status', 'posted_at', 'posted_at_precision']
        writer = csv.writer(output)
        writer.writerow(fields)
        for item in result['items']:
            values = []
            for field in fields:
                value = str(item.get(field) or '')
                values.append("'" + value if value.lstrip().startswith(('=', '+', '-', '@')) else value)
            writer.writerow(values)
        return Response(output.getvalue(), media_type='text/csv', headers={'Content-Disposition': 'attachment; filename="aaroh-opportunities.csv"'})

    return router
