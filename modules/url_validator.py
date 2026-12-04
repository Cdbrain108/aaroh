"""Role-specific availability checks with source-bound evidence and no deletion."""
import asyncio
from typing import Dict, Any, List
from datetime import datetime, timezone
from urllib.parse import urljoin, urlsplit
import httpx
from modules.evidence_discovery import resolve_public_host
from modules.web_safety import public_job_url
from modules.posting_verifier import inspect_posting, make_verification, PostingPage, application_form_present, ashby_form_has_fields
from modules.vacancy_contract import content_digest, is_saved_employer_preview, posting_fingerprint, specific_posting_url, utc_time
from modules.job_serialization import json_object

# Compatibility for board adapters; relevance is decided by opportunity_policy.
IRRELEVANT_TITLES = ['marketing', 'sales', 'business development', 'accounts payable']


async def check_url_health(url, expected_title='', client=None, timeout=8.0, verify_tls=True, expected_company='', reader=None):
    own = client is None
    client = client or httpx.AsyncClient(timeout=timeout, verify=True, follow_redirects=False)
    result = dict(url=url, availability_state='UNKNOWN', is_active=True, status_code=0,
                  reason='Availability not verified.', page_title='', is_generic_landing=False)
    original_host = urlsplit(url).hostname
    try:
        for _ in range(6):
            if not public_job_url(url):
                result.update(reason='Not a public HTTP posting URL.', is_active=False)
                return result
            await resolve_public_host(url)
            response = await client.get(url, follow_redirects=False)
            result.update(url=str(response.url), status_code=response.status_code)
            if response.status_code not in {301,302,303,307,308}:
                break
            url = urljoin(str(response.url), response.headers.get('location',''))
        else:
            result['reason'] = 'Too many redirects.'
            return result
        final = str(response.url)
        if any(part in final.lower() for part in ['/login','/signin','/auth','accounts.google.']):
            result.update(availability_state='NEEDS_LOGIN', reason='The posting requires authentication.')
        elif response.status_code in {401,403,429,999}:
            result.update(availability_state='BLOCKED', reason=f'Source blocked the check (HTTP {response.status_code}).')
        elif response.status_code in {404,410}:
            result.update(availability_state='CLOSED', is_active=False, reason=f'Posting unavailable (HTTP {response.status_code}).')
        elif response.status_code != 200:
            result['reason'] = f'Availability check failed (HTTP {response.status_code}).'
        elif len(response.text) > 8_000_000:
            result['reason'] = 'Posting exceeds response limit.'
        else:
            parsed = inspect_posting(response.text, final, expected_title, expected_company)
            if (reader and parsed['state'] not in {'BLOCKED', 'NEEDS_LOGIN', 'CLOSED'}
                    and urlsplit(final).hostname == original_host and specific_posting_url(final)):
                try:
                    capture = await reader.read(response.text, final, expected_title, expected_company, client)
                except Exception:
                    capture = None
                if capture:
                    rendered, description, fields = capture
                    inspected = inspect_posting(rendered, final, expected_title, expected_company)
                    if inspected['state'] in {'BLOCKED', 'NEEDS_LOGIN', 'CLOSED'}:
                        parsed = inspected
                    else:
                        from modules.employer_jd import expands_preview
                        if parsed['identity_verified'] and expands_preview(parsed['description'], description):
                            result['employer_preview_hash'] = content_digest(parsed['description'])
                        if inspected['identity_verified']:
                            parsed = inspected
                        parsed.update(description=description, identity_verified=True, title=expected_title, company=expected_company)
                        result['employer_dom_url'] = final
                        result['employer_fields'] = fields
            if parsed['state'] == 'OPEN' and not parsed.get('application_route_verified'):
                route = parsed['application_url']
                # An Apply label does not prove that its destination still works.
                for _ in range(6):
                    if not public_job_url(route):
                        break
                    await resolve_public_host(route)
                    destination = await client.get(route, follow_redirects=False)
                    if destination.status_code in {301,302,303,307,308}:
                        route = urljoin(str(destination.url), destination.headers.get('location',''))
                        continue
                    if destination.status_code == 200 and len(destination.text) < 8_000_000:
                        page = PostingPage(destination.text)
                        import re
                        blocked = re.search(r'captcha|verify (?:that )?you are human|no longer accepting|applications are (?:now )?closed', ' '.join(page.text), re.I)
                        parsed['application_route_verified'] = bool(application_form_present(page) and not blocked)
                    break
                if not parsed.get('application_route_verified') and parsed.get('ashby_org') and parsed.get('ashby_posting_id'):
                    # Ashby SPAs render their form client-side from ApiJobPosting JSON schema.
                    gql_url = 'https://jobs.ashbyhq.com/api/non-user-graphql?op=ApiJobPosting'
                    try:
                        await resolve_public_host(gql_url)
                        gql = await client.post(
                            gql_url,
                            json={
                                'operationName': 'ApiJobPosting',
                                'variables': {
                                    'organizationHostedJobsPageName': parsed['ashby_org'],
                                    'jobPostingId': parsed['ashby_posting_id'],
                                },
                                'query': (
                                    'query ApiJobPosting($organizationHostedJobsPageName: String!, $jobPostingId: String!) {'
                                    ' jobPosting(organizationHostedJobsPageName: $organizationHostedJobsPageName, jobPostingId: $jobPostingId) {'
                                    ' id isListed applicationForm { sections { fieldEntries { field isRequired } } }'
                                    ' } }'
                                ),
                            },
                        )
                        if gql.status_code == 200:
                            jp = (gql.json().get('data') or {}).get('jobPosting') or {}
                            if jp.get('isListed') is True and ashby_form_has_fields(jp.get('applicationForm') or {}):
                                parsed['application_route_verified'] = True
                            elif jp.get('isListed') is False:
                                parsed.update(state='CLOSED', reason='The Ashby posting is no longer listed.')
                    except Exception:
                        pass
                if parsed['state'] == 'OPEN' and not parsed.get('application_route_verified'):
                    parsed.update(state='UNKNOWN', reason='Posting found, but its application form could not be verified.')
            result.update(parsed, availability_state=parsed['state'], is_active=parsed['state']!='CLOSED')
        result['state'] = result['availability_state']
        return result
    except Exception as error:
        result.update(state='UNKNOWN', availability_state='UNKNOWN', reason=f'Check unavailable: {type(error).__name__}')
        return result
    finally:
        if own:
            await client.aclose()


async def batch_validate_jobs(
    jobs: List[Dict[str, Any]],
    concurrency: int = 8,
    verify_tls: bool = True,
    reader=None,
) -> List[Dict[str, Any]]:
    """
    Validates a list of job dicts concurrently and appends 'url_health' info.
    """
    semaphore = asyncio.Semaphore(concurrency)
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/123.0.0.0 Safari/537.36"
        ),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"
    }

    async with httpx.AsyncClient(headers=headers, follow_redirects=True, timeout=8.0, verify=verify_tls) as client:
        async def _check(job: Dict[str, Any]) -> Dict[str, Any]:
            async with semaphore:
                url = job.get("job_url", "")
                title = job.get("title", "")
                options = {}
                posting_url = url
                if reader is not None:
                    from modules.employer_jd import employer_posting_url
                    direct = employer_posting_url(job)
                    if direct:
                        options['reader'] = reader
                        posting_url = direct
                health = await check_url_health(posting_url, expected_title=title, client=client, verify_tls=verify_tls, expected_company=job.get("company", ""), **options)
                job_copy = dict(job)
                if posting_url != url and not health.get('employer_dom_url'):
                    # A dead or unrelated off-site link cannot close the original vacancy.
                    job_copy['employer_link_unconfirmed'] = True
                    return job_copy
                job_copy["url_health"] = health
                if health.get('identity_verified') and health.get('description'):
                    job_copy['description'] = health['description']
                    job_copy['description_source'] = 'page_fetch'
                verification = make_verification(job_copy, {**health, 'state': health['availability_state']})
                if health.get('identity_verified') and is_saved_employer_preview(job, health.get('description')):
                    # Keep the full text and its capture date. This check attests only to the preview.
                    health.pop('employer_dom_url', None)
                    job_copy['description'] = job['description']
                job_copy['evidence'] = {**json_object(job_copy.get('evidence')), 'verification': verification}
                if options:
                    job_copy['evidence']['employer_jd_checked_at'] = verification['checked_at']
                if health.get('employer_dom_url'):
                    from modules.employer_jd import source_quotes
                    previous = json_object(job_copy['evidence'].get('employer_jd'))
                    digest = verification['content_hash']
                    quotes = previous.get('quotes') if previous.get('content_hash') == digest else None
                    job_copy['evidence']['employer_jd'] = {
                        'source_url': health['employer_dom_url'], 'captured_at': verification['checked_at'],
                        'fields': health['employer_fields'],
                        'content_hash': digest, 'preview_hash': health.get('employer_preview_hash'),
                        'quotes': quotes or await source_quotes(job_copy['description']),
                    }
                job_copy['availability_checked_at'] = utc_time(verification['checked_at'])
                job_copy['availability_expires_at'] = utc_time(verification['expires_at'])
                job_copy["availability_status"] = health["availability_state"]
                job_copy["is_link_active"] = health["is_active"]
                job_copy["link_status_reason"] = health["reason"]
                return job_copy

        results = await asyncio.gather(*[_check(j) for j in jobs])
        return results


async def audit_and_update_job_availability(concurrency: int = 8, limit=None, due_only=False, *, job_ids=None, reader=None) -> Dict[str, Any]:
    """
    Non-destructive audit of all jobs in the SQLite ledger.
    Updates each record's availability_status: OPEN | CLOSED | BLOCKED | UNKNOWN | NEEDS_LOGIN.
    NEVER deletes rows!
    If a job is CLOSED and not in sticky status, moves status to ARCHIVED_CLOSED with reason.
    """
    from db.database import SessionLocal, JobPosting, STICKY_STATUSES

    db = SessionLocal()
    try:
        query = db.query(JobPosting)
        if job_ids is not None:
            query = query.filter(JobPosting.job_id.in_(job_ids))
        if due_only:
            from sqlalchemy import case, or_
            from datetime import timedelta
            cutoff = datetime.now(timezone.utc).replace(tzinfo=None)-timedelta(hours=6)
            query = query.filter(or_(JobPosting.availability_checked_at.is_(None),
                                     JobPosting.availability_checked_at < cutoff))
            query = query.order_by(case(
                (JobPosting.eligibility_status == 'ELIGIBLE', 0),
                (JobPosting.eligibility_status == 'NEEDS_REVIEW', 1), else_=2))
        query = query.order_by(JobPosting.availability_checked_at.asc(), JobPosting.id.desc())
        if limit is not None: query = query.limit(limit)
        jobs = query.all()
        if not jobs:
            return {"total_checked": 0, "saved": 0, "superseded": 0, "open": 0, "closed": 0, "blocked": 0, "unknown": 0, "needs_login": 0, "archived": 0}

        job_dicts = [j.to_dict() for j in jobs]
        originals = {job['job_id']: job for job in job_dicts}
        versions = {j.job_id: j.updated_at for j in jobs}
        db.rollback()
        validated = await batch_validate_jobs(job_dicts, concurrency=concurrency, **({'reader': reader} if reader else {}))

        counts = {"open": 0, "closed": 0, "blocked": 0, "unknown": 0, "needs_login": 0, "archived": 0}

        # Map by job_id for atomic database update
        db.connection().exec_driver_sql("BEGIN IMMEDIATE")
        job_map = {j.job_id: j for j in db.query(JobPosting).filter(JobPosting.job_id.in_(versions)).all()}
        now_utc = datetime.now(timezone.utc)
        saved = 0
        captured = quoted = unconfirmed = 0

        for v in validated:
            jid = v["job_id"]
            db_job = job_map.get(jid)
            if not db_job:
                continue
            current_evidence = json_object(db_job.evidence)
            if db_job.updated_at != versions[jid]:
                # Rediscovery and user decisions also touch updated_at. Only
                # changed posting inputs or another verifier supersede this check.
                original = originals[jid]
                if (posting_fingerprint(db_job.to_dict()) != posting_fingerprint(original)
                        or current_evidence.get('verification') != json_object(original.get('evidence')).get('verification')):
                    continue
            if v.get('employer_link_unconfirmed'):
                import json
                db_job.evidence = json.dumps({**current_evidence, 'employer_jd_checked_at': now_utc.isoformat()})
                unconfirmed += 1
                continue

            health = v.get("url_health", {})
            state = health.get("availability_state", "UNKNOWN")
            reason = health.get("reason", "")

            # Update availability status
            db_job.availability_status = state
            verification = json_object(v.get('evidence')).get('verification')
            if verification:
                import json
                merged = {**current_evidence, 'verification': verification}
                incoming = json_object(v.get('evidence'))
                if reader and incoming.get('employer_jd_checked_at'):
                    merged['employer_jd_checked_at'] = incoming['employer_jd_checked_at']
                if health.get('employer_dom_url'):
                    merged['employer_jd'] = incoming['employer_jd']
                    captured += 1
                    quoted += int(bool(incoming['employer_jd']['quotes']))
                db_job.evidence = json.dumps(merged)
                db_job.availability_checked_at = utc_time(v.get('availability_checked_at'))
                db_job.availability_expires_at = utc_time(v.get('availability_expires_at'))
                if health.get('identity_verified') and health.get('description') and v.get('description_source') == 'page_fetch':
                    db_job.description = v['description']
                    db_job.description_source = 'page_fetch' 
                    db_job.lead_only = len(db_job.description or '') < 200

            if state == "OPEN":
                counts["open"] += 1
            elif state == "BLOCKED":
                counts["blocked"] += 1
            elif state == "NEEDS_LOGIN":
                counts["needs_login"] += 1
            elif state == "UNKNOWN":
                counts["unknown"] += 1
            elif state == "CLOSED":
                counts["closed"] += 1
                # If job is already approved, applied, or submitted, NEVER downgrade or overwrite its sticky decision!
                if db_job.status in STICKY_STATUSES or (db_job.decision_status or 'NONE') != 'NONE':
                    pass
                else:
                    db_job.status = "ARCHIVED_CLOSED"
                    counts["archived"] += 1

            db_job.updated_at = now_utc
            saved += 1

        db.commit()

        return {
            "status": "success",
            "total_checked": len(jobs),
            "saved": saved,
            "superseded": len(validated) - saved - unconfirmed,
            "unconfirmed_employer_links": unconfirmed,
            "dom_captured": captured,
            "with_source_quotes": quoted,
            "open": counts["open"],
            "closed": counts["closed"],
            "blocked": counts["blocked"],
            "unknown": counts["unknown"],
            "needs_login": counts["needs_login"],
            "archived_closed": counts["archived"]
        }
    finally:
        db.close()


# Backwards compatibility alias
purge_and_recheck_saved_jobs = audit_and_update_job_availability


async def recheck_due_jobs():
    from modules.discovery_settings import load_discovery_settings
    settings = load_discovery_settings()
    return await audit_and_update_job_availability(concurrency=settings.concurrency,
                                                   limit=settings.recheck_limit, due_only=True)
