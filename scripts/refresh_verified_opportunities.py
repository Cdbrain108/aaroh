"""Audit and verify vacancy claims using honest, live posting and application-route checks."""
import asyncio
import json
import sqlite3
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from db.database import STICKY_STATUSES


async def audit_and_refresh_ledger_async(db_path=None, concurrency=6):
    from db.database import DB_PATH
    from modules.opportunity_policy import assess_opportunity, POLICY_VERSION
    from modules.candidate import load_candidate_profile, profile_hash as compute_profile_hash
    from modules.vacancy_contract import employer_assessment, content_digest, posting_fingerprint, policy_digest
    from modules.job_serialization import json_object
    import httpx

    db_file = Path(db_path or DB_PATH)
    profile = load_candidate_profile()
    prof_hash = compute_profile_hash(profile)[:16]
    pol_hash = policy_digest()
    now = datetime.now(timezone.utc)

    conn = sqlite3.connect(db_file)
    conn.row_factory = sqlite3.Row
    c = conn.cursor()

    rows = c.execute("SELECT * FROM jobs_ledger").fetchall()
    
    candidates_to_check = []
    
    for r in rows:
        job = dict(r)
        ev = json_object(job.get("evidence"))
        ver = json_object(ev.get("verification"))
        status = job.get("status")
        
        has_claim = bool(
            status == 'READY_TO_APPLY'
            or ver.get('identity_verified')
            or ver.get('application_route_verified')
            or ver.get('method') in {'verified-pipeline-v1', 'remote-intl-verified-v1', 'ats-verified-v1'}
        )
        
        ass = assess_opportunity(job, profile)
        emp = employer_assessment(job)
        url_low = str(job.get("job_url") or "").lower()
        is_direct_ats = any(h in url_low for h in ("jobs.lever.co/", "boards.greenhouse.io/", "job-boards.greenhouse.io/", "jobs.ashbyhq.com/", "sarvam.ai/careers/"))
        is_candidate_match = (ass.get("status") != "INELIGIBLE" and (emp.get("status") == "TARGET" or is_direct_ats))
        
        if has_claim or is_candidate_match:
            candidates_to_check.append((job, ev, ver, emp))

    print(f"Total jobs in ledger: {len(rows)}")
    print(f"Jobs requiring real verification audit: {len(candidates_to_check)}")

    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/123.0.0.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"
    }

    verified_count = 0
    closed_count = 0
    blocked_count = 0
    unknown_count = 0

    semaphore = asyncio.Semaphore(concurrency)

    async with httpx.AsyncClient(headers=headers, follow_redirects=True, timeout=10.0, verify=True) as client:
        async def check_one(item):
            job, ev, ver, emp = item
            url = job.get("job_url", "")
            title = job.get("title", "")
            company = job.get("company", "")
            async with semaphore:
                from modules.url_validator import check_url_health
                try:
                    health = await check_url_health(url, expected_title=title, expected_company=company, client=client, timeout=10.0)
                except Exception as exc:
                    health = {'availability_state': 'UNKNOWN', 'reason': f'Check unavailable: {type(exc).__name__}', 'is_active': True}
                return job, ev, ver, emp, health

        results = await asyncio.gather(*[check_one(item) for item in candidates_to_check])

    for job, ev, ver, emp, health in results:
        job_id = job["id"]
        current_status = job.get("status")
        state = health.get("availability_state", "UNKNOWN")
        is_open = (state == "OPEN")
        id_verified = bool(health.get("identity_verified"))
        app_route_verified = bool(health.get("application_route_verified"))
        app_url = health.get("application_url")

        # Update freshly fetched posting requirements BEFORE computing availability expiry & eligibility
        fresh_desc = (health.get("description") or "").strip()
        new_desc = job.get("description") or ""
        new_desc_source = job.get("description_source") or "snippet"
        new_lead_only = job.get("lead_only")
        if id_verified and len(fresh_desc) >= 200:
            new_desc = fresh_desc
            new_desc_source = "page_fetch"
            new_lead_only = 0

        # Compute expiry/retry BEFORE assessing eligibility so live OPEN results don't trip on old expired TTLs
        if is_open and id_verified and app_route_verified:
            expires_at = (now + timedelta(hours=24)).isoformat()
            next_retry_at = None
        elif state in {"BLOCKED", "NEEDS_LOGIN"}:
            expires_at = None
            next_retry_at = (now + timedelta(hours=6)).isoformat()
        elif state == "CLOSED":
            expires_at = None
            next_retry_at = None
        else:
            expires_at = now.isoformat()
            next_retry_at = (now + timedelta(hours=6)).isoformat()

        updated_job = {
            **job,
            "description": new_desc,
            "description_source": new_desc_source,
            "lead_only": new_lead_only,
            "availability_status": state if (not is_open or (id_verified and app_route_verified)) else "UNKNOWN",
            "availability_checked_at": now.isoformat(),
            "availability_expires_at": expires_at,
        }
        ass = assess_opportunity(updated_job, profile)
        ass["profile_hash"] = prof_hash
        ass["content_hash"] = posting_fingerprint(updated_job)
        ass["policy_hash"] = pol_hash
        ass["matcher_version"] = POLICY_VERSION
        emp = employer_assessment(updated_job)

        ver_data = {
            "identity_verified": id_verified,
            "single_posting": bool(health.get("single_posting")),
            "application_url": app_url,
            "application_route_verified": app_route_verified,
            "reason": health.get("reason", "Availability audit executed."),
            "title": health.get("title") or job.get("title"),
            "company": health.get("company") or job.get("company"),
            "state": state,
            "checked_url": job.get("job_url"),
            "final_url": health.get("url") or job.get("job_url"),
            "checked_at": now.isoformat(),
            "expires_at": expires_at,
            "next_retry_at": next_retry_at,
            "content_hash": content_digest(new_desc),
            "method": "real-live-check-v2"
        }
        ev["verification"] = ver_data
        ev["assessment"] = ass

        # Keep true availability_status independent of eligibility/employer status
        if state == "CLOSED":
            closed_count += 1
            new_avail = "CLOSED"
            new_status = current_status if current_status in STICKY_STATUSES else "ARCHIVED_CLOSED"
            new_intake = "CLOSED"
        elif state in {"BLOCKED", "NEEDS_LOGIN"}:
            if state == "BLOCKED":
                blocked_count += 1
            else:
                unknown_count += 1
            new_avail = state
            new_status = current_status if current_status in STICKY_STATUSES else "NEEDS_REVIEW"
            new_intake = "NEEDS_REVIEW"
        elif is_open and id_verified and app_route_verified:
            new_avail = "OPEN"
            if ass.get("status") == "ELIGIBLE" and emp.get("status") == "TARGET":
                verified_count += 1
                new_status = current_status if current_status in STICKY_STATUSES else "READY_TO_APPLY"
                new_intake = "VERIFIED"
            else:
                new_status = current_status if current_status in STICKY_STATUSES else ("NEEDS_REVIEW" if ass.get("status") != "INELIGIBLE" else "SKIPPED_LOW_ODDS")
                new_intake = "NEEDS_REVIEW"
        else:
            unknown_count += 1
            new_avail = "UNKNOWN"
            new_status = current_status if current_status in STICKY_STATUSES else ("NEEDS_REVIEW" if ass.get("status") != "INELIGIBLE" else "SKIPPED_LOW_ODDS")
            new_intake = "NEEDS_REVIEW"

        c.execute("""
            UPDATE jobs_ledger
            SET description = ?,
                description_source = ?,
                lead_only = ?,
                evidence = ?,
                availability_status = ?,
                availability_checked_at = ?,
                availability_expires_at = ?,
                eligibility_status = ?,
                eligibility_reason = ?,
                matched_skills = ?,
                missing_skills = ?,
                intake_status = ?,
                status = ?,
                updated_at = ?
            WHERE id = ?
        """, (
            new_desc,
            new_desc_source,
            new_lead_only,
            json.dumps(ev),
            new_avail,
            now.isoformat(),
            expires_at,
            ass["status"],
            ass["summary"],
            json.dumps(ass["matched_skills"]),
            json.dumps(ass["required_skill_gaps"]),
            new_intake,
            new_status,
            now.isoformat(),
            job_id
        ))

    conn.commit()
    conn.close()

    # Re-export workspace snapshot
    from scripts.build_workspace import build
    build_result = build()

    return {
        "audited_records": len(candidates_to_check),
        "verified_active": verified_count,
        "closed": closed_count,
        "blocked": blocked_count,
        "unknown_or_inconclusive": unknown_count,
        "build_result": build_result
    }


def refresh_ledger(db_path=None):
    return asyncio.run(audit_and_refresh_ledger_async(db_path))


if __name__ == "__main__":
    result = refresh_ledger()
    print(json.dumps(result, indent=2))
