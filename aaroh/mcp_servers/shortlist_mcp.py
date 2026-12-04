"""Optional Aaroh shortlist & workspace MCP server (stdio + Streamable HTTP)."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from aaroh.mail_mcp import deliver_resume_mail_digest
from aaroh.models import PortalJobImportItem, ProfileInput, TrackerStatus
from aaroh.resume import find_resume_evidence
from aaroh.safety import canonicalize_url, extract_registrable_domain, is_public_http_url, stable_hash
from aaroh.storage import AarohLedger, DEFAULT_DB_PATH

READ_ONLY_LOCAL = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
WRITE_LOCAL = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False)


def create_shortlist_mcp_server(ledger: AarohLedger, legacy_path: Path | None = None) -> MCPServer:
    """Create the candidate-facing Aaroh shortlist MCP server."""
    server = MCPServer(
        name="aaroh-shortlist",
        title="Aaroh Shortlist MCP",
        version="2.0.0",
        instructions=(
            "Inspect verified job matches, evidence citations, unknowns, and run status from Aaroh. "
            "Record Applied only when the candidate confirms they submitted on the employer site."
        ),
    )

    @server.tool(
        name="list_verified_matches",
        description="List ranked matches from Aaroh with eligibility, unknowns, verification state, and official links.",
        annotations=READ_ONLY_LOCAL,
        structured_output=True,
    )
    def list_verified_matches(
        limit: int = 10,
        offset: int = 0,
        query: str = "",
        status: str = "all",
        eligibility: str = "all",
    ) -> dict[str, Any]:
        jobs = ledger.list_jobs_with_details()
        q = (query or "").strip().lower()
        filtered = []
        for job in jobs:
            if status != "all" and job.get("tracker_status") != status:
                continue
            elig = job.get("match_eligibility") or "review_needed"
            if eligibility != "all" and elig != eligibility:
                continue
            if q and not any(
                q in str(job.get(k) or "").lower()
                for k in ("title", "company", "location", "description")
            ):
                continue
            filtered.append(
                {
                    "job_id": job["job_id"],
                    "title": job["title"],
                    "company": job["company"],
                    "location": job["location"],
                    "work_mode": job["work_mode"],
                    "eligibility": elig,
                    "score": job.get("match_score") or 0,
                    "listing_verification": job["listing_verification"],
                    "apply_url_verification": job["apply_url_verification"],
                    "official_apply_url": job["official_apply_url"],
                    "posted_at": job["posted_at"],
                    "posted_at_precision": job["posted_at_precision"],
                    "tracker_status": job["tracker_status"],
                    "unknowns": (job.get("breakdown") or {}).get("unknowns", []),
                    "matched_skills": (job.get("breakdown") or {}).get("matched_skills", []),
                }
            )
        clamped_limit = max(1, min(limit, 50))
        clamped_offset = max(0, offset)
        return {
            "total": len(filtered),
            "offset": clamped_offset,
            "matches": filtered[clamped_offset : clamped_offset + clamped_limit],
        }

    @server.tool(
        name="get_match_evidence",
        description="Get full posting evidence, observations, unknowns, contacts, and matching résumé excerpts for one job.",
        annotations=READ_ONLY_LOCAL,
        structured_output=True,
    )
    def get_match_evidence(job_id: str) -> dict[str, Any]:
        detail = ledger.get_job_detail(job_id)
        if not detail:
            return {"ok": False, "error": "Job not found."}
        prof = ledger.get_profile()
        resume_text = (prof or {}).get("profile", {}).get("resume_text", "")
        matched = (detail.get("breakdown") or {}).get("matched_skills", [])
        return {
            "ok": True,
            "job": {
                "job_id": detail["job_id"],
                "title": detail["title"],
                "company": detail["company"],
                "location": detail["location"],
                "official_apply_url": detail["official_apply_url"],
                "listing_verification": detail["listing_verification"],
                "apply_url_verification": detail["apply_url_verification"],
                "tracker_status": detail["tracker_status"],
                "description": (detail.get("description") or "")[:6500],
            },
            "breakdown": detail.get("breakdown"),
            "resume_evidence": find_resume_evidence(resume_text, matched, limit=4),
            "observations": detail.get("observations", []),
            "contacts": detail.get("contacts", []),
        }

    @server.tool(
        name="get_run_status",
        description="Check the latest or specified research run status, provider outcomes, and quota telemetry.",
        annotations=READ_ONLY_LOCAL,
        structured_output=True,
    )
    def get_run_status(run_id: str | None = None) -> dict[str, Any]:
        run = ledger.get_run(run_id) if run_id else (ledger.list_runs(limit=1)[0] if ledger.list_runs(limit=1) else None)
        return {
            "run": run,
            "sources": ledger.list_sources(),
            "quotas": ledger.list_quotas(),
        }

    @server.tool(
        name="set_profile",
        description="Save or replace the candidate profile without exposing raw résumé text in the response.",
        annotations=WRITE_LOCAL,
        structured_output=True,
    )
    def set_profile(
        resume_text: str = "",
        roles: list[str] | None = None,
        skills: list[str] | None = None,
        locations: list[str] | None = None,
        workplace: str = "any",
        boards: list[str] | None = None,
    ) -> dict[str, Any]:
        model = ProfileInput(
            resume_text=resume_text,
            roles=roles or [],
            skills=skills or [],
            locations=locations or ["Bengaluru"],
            workplace=workplace,  # type: ignore[arg-type]
            boards=boards or [],
        )
        saved = ledger.save_profile(model)
        redacted = dict(saved["profile"])
        redacted["has_resume"] = bool(redacted.pop("resume_text", ""))
        return {"profile_version": saved["profile_version"], "profile": redacted}

    @server.tool(
        name="import_portal_jobs",
        description="Import selected candidate-provided HTTPS portal listings without fetching those portals.",
        annotations=WRITE_LOCAL,
        structured_output=True,
    )
    def import_portal_jobs(jobs: list[dict[str, Any]]) -> dict[str, Any]:
        from aaroh.models import ApplyUrlVerificationStatus, ListingVerificationStatus, NormalizedPosting
        from aaroh.ats_adapters import normalize_work_mode
        from aaroh.models import utc_now_iso

        if not 1 <= len(jobs) <= 20:
            return {"ok": False, "error": "Import between 1 and 20 listings at a time."}
        parsed = [PortalJobImportItem(**item) for item in jobs]
        postings: list[NormalizedPosting] = []
        now = utc_now_iso()
        for item in parsed:
            if not is_public_http_url(item.url, https_only=True):
                return {"ok": False, "error": f"Portal listing URL must be a public HTTPS link: {item.url}"}
            canon = canonicalize_url(item.url)
            host = extract_registrable_domain(canon)
            jid = f"portal:{stable_hash(canon, 20)}"
            cid = f"co-{stable_hash((item.company or host).lower(), 10)}"
            postings.append(
                NormalizedPosting(
                    job_id=jid,
                    source_id=f"portal:{host}",
                    company_id=cid,
                    company=item.company or host,
                    company_domain=host,
                    title=item.title.strip(),
                    location=item.location.strip(),
                    work_mode=normalize_work_mode(item.workplace, item.location),  # type: ignore[arg-type]
                    description=item.description.strip(),
                    official_apply_url=item.url.strip(),
                    source_url=canon,
                    posted_at=item.posted_at,
                    posted_at_precision="exact" if item.posted_at else "unknown",
                    listing_verification=ListingVerificationStatus.UNVERIFIED_LEAD,
                    apply_url_verification=ApplyUrlVerificationStatus.PORTAL_IMPORT,
                    snapshot_completeness="lead_only",
                    imported=True,
                )
            )
        ledger.upsert_jobs_direct(postings)
        return {"ok": True, "imported": len(postings), "job_ids": [p.job_id for p in postings], "checked_at": now}

    @server.tool(
        name="set_application_status",
        description="Update candidate manual application tracker status (new, shortlisted, applied, skipped).",
        annotations=WRITE_LOCAL,
        structured_output=True,
    )
    def set_application_status(job_id: str, status: str, note: str | None = None) -> dict[str, Any]:
        return ledger.set_tracker_status(job_id, TrackerStatus(status), note=note)

    resolved_legacy = legacy_path or Path(os.getenv("AUTOAPPLY_DB_PATH") or DEFAULT_DB_PATH.with_name("jobs_ledger.sqlite"))

    @server.tool(
        name="preview_resume_mail_digest",
        description="Rank matched AI jobs against résumé/skills and build a Mail MCP digest preview.",
        annotations=READ_ONLY_LOCAL,
        structured_output=True,
    )
    def preview_resume_mail_digest(
        recipient_email: str = "",
        fresher_only: bool = True,
        resume_text: str = "",
        skills: list[str] | None = None,
        max_jobs: int = 10,
    ) -> dict[str, Any]:
        return deliver_resume_mail_digest(
            ledger, resolved_legacy, recipient_email=recipient_email, fresher_only=fresher_only,
            resume_text=resume_text, skills=skills, max_jobs=max_jobs, preview_only=True,
        )

    @server.tool(
        name="send_resume_mail_digest",
        description="Send or dry-run résumé-matched AI job digest email via Mail MCP.",
        annotations=WRITE_LOCAL,
        structured_output=True,
    )
    def send_resume_mail_digest(
        recipient_email: str = "",
        fresher_only: bool = True,
        resume_text: str = "",
        skills: list[str] | None = None,
        max_jobs: int = 10,
        preview_only: bool = False,
    ) -> dict[str, Any]:
        return deliver_resume_mail_digest(
            ledger, resolved_legacy, recipient_email=recipient_email, fresher_only=fresher_only,
            resume_text=resume_text, skills=skills, max_jobs=max_jobs, preview_only=preview_only,
        )

    return server


def main() -> None:
    db_path = os.getenv("AAROH_DB_PATH")
    ledger = AarohLedger(db_path)
    server = create_shortlist_mcp_server(ledger)
    transport = "streamable-http" if "--http" in sys.argv else "stdio"
    server.run(transport=transport)


if __name__ == "__main__":
    main()
