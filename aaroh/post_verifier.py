"""Continuous live verification for Aaroh postings ordered by oldest last_checked_at."""
from __future__ import annotations

import asyncio
import json
import re
from typing import Any
from urllib.parse import urlsplit

import httpx

from aaroh.models import ApplyUrlVerificationStatus, ListingVerificationStatus, utc_now_iso
from aaroh.safety import is_public_http_url, safe_public_get
from aaroh.storage import AarohLedger

CLOSED_PATTERNS = re.compile(
    r"(no longer accepting applications|this job (?:is )?(?:closed|expired|no longer available)|"
    r"position has been filled|job not found|role has been filled)",
    re.I,
)
ATS_HOST_SUFFIXES = ("lever.co", "ashbyhq.com", "greenhouse.io", "workable.com", "smartrecruiters.com", "breezy.hr")
PORTAL_HOSTS = ("linkedin.com", "naukri.com", "indeed.com", "glassdoor.com", "wellfound.com", "foundit.in")
DATE_POSTED_RE = re.compile(r'"datePosted"\s*:\s*"([^"]{8,32})"')


def _is_official_host(url: str) -> bool:
    host = (urlsplit(url).hostname or "").lower()
    if any(host == p or host.endswith(f".{p}") for p in PORTAL_HOSTS):
        return False
    return bool(host)


async def _check_one(client: httpx.AsyncClient, row: dict[str, Any], sem: asyncio.Semaphore) -> dict[str, Any]:
    url = str(row.get("official_apply_url") or row.get("source_url") or "").strip()
    now = utc_now_iso()
    if not is_public_http_url(url):
        return {
            "job_id": row["job_id"],
            "listing_verification": ListingVerificationStatus.STALE_PARTIAL.value,
            "apply_url_verification": ApplyUrlVerificationStatus.BLOCKED_OR_INVALID.value,
            "checked_at": now,
        }
    async with sem:
        try:
            resp = await safe_public_get(client, url, timeout=8.0, max_bytes=350_000)
            status = int(resp.status_code)
            if status in {404, 410}:
                return {
                    "job_id": row["job_id"],
                    "listing_verification": ListingVerificationStatus.CLOSED.value,
                    "apply_url_verification": ApplyUrlVerificationStatus.BLOCKED_OR_INVALID.value,
                    "active": 0,
                    "checked_at": now,
                }
            if status in {401, 403, 429, 999} or status >= 500:
                return {
                    "job_id": row["job_id"],
                    "listing_verification": ListingVerificationStatus.STALE_PARTIAL.value,
                    "apply_url_verification": ApplyUrlVerificationStatus.BLOCKED_OR_INVALID.value,
                    "active": 0,
                    "checked_at": now,
                }
            if 200 <= status < 300:
                final_url = str(getattr(resp, "url", "") or url).lower()
                if any(tok in final_url for tok in ("/login", "/signin", "/auth", "accounts.google.")):
                    return {
                        "job_id": row["job_id"],
                        "listing_verification": ListingVerificationStatus.STALE_PARTIAL.value,
                        "apply_url_verification": ApplyUrlVerificationStatus.BLOCKED_OR_INVALID.value,
                        "active": 0,
                        "checked_at": now,
                    }
                body = resp.text[:40_000]
                if CLOSED_PATTERNS.search(body):
                    return {
                        "job_id": row["job_id"],
                        "listing_verification": ListingVerificationStatus.CLOSED.value,
                        "apply_url_verification": ApplyUrlVerificationStatus.VERIFIED_OFFICIAL.value if _is_official_host(url) else ApplyUrlVerificationStatus.PORTAL_IMPORT.value,
                        "active": 0,
                        "checked_at": now,
                    }
                posted = None
                if not row.get("posted_at"):
                    m = DATE_POSTED_RE.search(body)
                    if m:
                        posted = m.group(1)
                return {
                    "job_id": row["job_id"],
                    "listing_verification": ListingVerificationStatus.VERIFIED_OPEN.value,
                    "apply_url_verification": ApplyUrlVerificationStatus.VERIFIED_OFFICIAL.value if _is_official_host(url) else row.get("apply_url_verification"),
                    "posted_at": posted,
                    "checked_at": now,
                }
            return {
                "job_id": row["job_id"],
                "listing_verification": ListingVerificationStatus.STALE_PARTIAL.value,
                "apply_url_verification": ApplyUrlVerificationStatus.BLOCKED_OR_INVALID.value,
                "checked_at": now,
            }
        except Exception:
            return {"job_id": row["job_id"], "checked_at": now}


async def reverify_oldest_postings(ledger: AarohLedger, *, limit: int = 25) -> dict[str, Any]:
    """Re-verify the oldest-checked active postings and update live status & last_checked_at."""
    rows = ledger.list_oldest_checked_active_jobs(limit=limit)
    if not rows:
        return {"checked": 0, "verified_open": 0, "closed": 0}
    sem = asyncio.Semaphore(6)
    async with httpx.AsyncClient(trust_env=False, headers={"User-Agent": "AarohBot/2.0"}) as client:
        updates = await asyncio.gather(*(_check_one(client, row, sem) for row in rows))
    ledger.update_posting_verification_batch(list(updates))
    verified_open = sum(1 for u in updates if u.get("listing_verification") == ListingVerificationStatus.VERIFIED_OPEN.value)
    closed = sum(1 for u in updates if u.get("listing_verification") == ListingVerificationStatus.CLOSED.value)
    ledger.record_telemetry(
        run_id="post-verifier",
        category="crawler",
        provider="aaroh-verifier",
        tool_or_route="reverify_oldest_postings",
        status_class="ok",
        usage={"checked": len(updates), "verified_open": verified_open, "closed": closed},
    )
    return {"checked": len(updates), "verified_open": verified_open, "closed": closed}
