"""
Script to audit all jobs in jobs_ledger and check whether their hiring links/dates are still live.
Updates availability_status: OPEN, CLOSED, BLOCKED, NEEDS_LOGIN, UNKNOWN.
Non-destructive: Does NOT delete any records. Sets status='ARCHIVED_CLOSED' for closed postings.
"""
import sys
import os
sys.path.insert(0, os.path.abspath("."))

import asyncio
import sqlite3
import re
from datetime import datetime, timezone
from urllib.parse import urlparse
import httpx

DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "db", "jobs_ledger.sqlite")

CLOSED_PATTERNS = [
    re.compile(r"no longer accepting applications", re.I),
    re.compile(r"this job (?:has expired|is no longer available|is closed)", re.I),
    re.compile(r"applications (?:are )?(?:now )?closed", re.I),
    re.compile(r"position has been filled", re.I),
    re.compile(r"job opening (?:has been )?closed", re.I),
    re.compile(r"this posting has expired", re.I),
    re.compile(r"the job you are trying to view is no longer available", re.I),
    re.compile(r"page not found", re.I),
    re.compile(r"404 not found", re.I),
]

LOGIN_PATTERNS = ["/login", "/signin", "/auth", "accounts.google.com"]

from db.database import STICKY_STATUSES


async def check_single_url(client: httpx.AsyncClient, semaphore: asyncio.Semaphore, job: dict) -> dict:
    jid = job["job_id"]
    url = job["job_url"]
    current_avail = job.get("availability_status", "UNKNOWN")

    res = {
        "job_id": jid,
        "availability_status": current_avail,
        "status_code": 0,
        "reason": ""
    }

    if not url or not url.startswith("http"):
        res["availability_status"] = "CLOSED"
        res["reason"] = "Invalid URL"
        return res

    async with semaphore:
        try:
            r = await client.get(url, timeout=7.0, follow_redirects=True)
            res["status_code"] = r.status_code
            final_url = str(r.url)

            # Check HTTP codes
            if r.status_code in {404, 410}:
                res["availability_status"] = "CLOSED"
                res["reason"] = f"HTTP {r.status_code} - Page Not Found"
            elif r.status_code in {401, 403, 429, 999}:
                res["availability_status"] = "BLOCKED"
                res["reason"] = f"HTTP {r.status_code} - Access Blocked (Anti-Bot/Datacenter IP)"
            elif any(lp in final_url.lower() for lp in LOGIN_PATTERNS):
                res["availability_status"] = "NEEDS_LOGIN"
                res["reason"] = "Posting requires sign-in / login wall"
            elif r.status_code == 200:
                body = r.text[:150000] # Check first 150KB
                closed_match = next((p.search(body) for p in CLOSED_PATTERNS if p.search(body)), None)
                if closed_match:
                    res["availability_status"] = "CLOSED"
                    res["reason"] = f"Posting text indicates closed: '{closed_match.group(0)}'"
                else:
                    res["availability_status"] = "OPEN"
                    res["reason"] = "Active posting verified (HTTP 200)"
            else:
                res["availability_status"] = "UNKNOWN"
                res["reason"] = f"HTTP {r.status_code}"

        except httpx.TimeoutException:
            res["availability_status"] = "UNKNOWN"
            res["reason"] = "Connection Timeout"
        except httpx.ConnectError:
            res["availability_status"] = "CLOSED"
            res["reason"] = "Host Unreachable / DNS Failure"
        except Exception as e:
            res["availability_status"] = current_avail or "UNKNOWN"
            res["reason"] = f"Check failed: {type(e).__name__}"

    return res


async def run_liveness_audit(limit: int = 0, batch_size: int = 50, concurrency: int = 15):
    print(f"Connecting to database: {DB_PATH}")
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    c = conn.cursor()

    query = "SELECT id, job_id, title, company, job_url, portal, status, availability_status FROM jobs_ledger"
    if limit > 0:
        query += f" LIMIT {limit}"

    c.execute(query)
    jobs = [dict(row) for row in c.fetchall()]
    print(f"Total jobs to audit: {len(jobs)}")

    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
    }

    semaphore = asyncio.Semaphore(concurrency)
    now_iso = datetime.now(timezone.utc).isoformat()

    counts = {"OPEN": 0, "CLOSED": 0, "BLOCKED": 0, "NEEDS_LOGIN": 0, "UNKNOWN": 0, "ARCHIVED": 0}

    async with httpx.AsyncClient(headers=headers, timeout=8.0, follow_redirects=True, verify=False) as client:
        # Process in chunks of batch_size
        total = len(jobs)
        for i in range(0, total, batch_size):
            chunk = jobs[i:i + batch_size]
            tasks = [check_single_url(client, semaphore, j) for j in chunk]
            results = await asyncio.gather(*tasks)

            for res, j in zip(results, chunk):
                state = res["availability_status"]
                counts[state] = counts.get(state, 0) + 1
                jid = res["job_id"]

                # If closed and not sticky, update status to ARCHIVED_CLOSED
                is_sticky = j["status"] in STICKY_STATUSES
                new_status = j["status"]
                if state == "CLOSED" and not is_sticky:
                    new_status = "ARCHIVED_CLOSED"
                    counts["ARCHIVED"] += 1

                c.execute("""
                    UPDATE jobs_ledger
                    SET availability_status = ?,
                        availability_checked_at = ?,
                        status = ?
                    WHERE job_id = ?
                """, (state, now_iso, new_status, jid))

            conn.commit()
            processed = min(i + batch_size, total)
            print(f"Progress: {processed}/{total} ({(processed/total)*100:.1f}%) | "
                  f"Open: {counts['OPEN']}, Closed: {counts['CLOSED']} (Archived: {counts['ARCHIVED']}), "
                  f"Blocked: {counts['BLOCKED']}, Login: {counts['NEEDS_LOGIN']}, Unknown: {counts['UNKNOWN']}")

    conn.close()
    print("\n--- FINAL AUDIT SUMMARY ---")
    print(f"Total Audited: {total}")
    print(f"Verified OPEN: {counts['OPEN']}")
    print(f"Confirmed CLOSED: {counts['CLOSED']} (Archived in ledger: {counts['ARCHIVED']})")
    print(f"Access BLOCKED: {counts['BLOCKED']}")
    print(f"Requires LOGIN: {counts['NEEDS_LOGIN']}")
    print(f"UNKNOWN / Timeout: {counts['UNKNOWN']}")
    return counts


if __name__ == "__main__":
    limit = int(sys.argv[1]) if len(sys.argv) > 1 else 0
    concurrency = int(sys.argv[2]) if len(sys.argv) > 2 else 15
    asyncio.run(run_liveness_audit(limit=limit, concurrency=concurrency))
