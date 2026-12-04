"""
Shared Ingestion Service for AutoApply-MCP
==========================================
All discovery adapters (JobSpy, DDG dorks, Telegram channels, ATS boards, VM sync bridge)
MUST route raw leads through this module.

Core Invariants:
1. Pure, lossless text normalization: missing values are None (never string "None" or "nan").
2. Explicit RawLead data model capturing source, URL, title, company, description, date, and evidence.
3. Strict Description Verification: Leads with <200 characters of text are flagged as NEEDS_DETAILS, NEVER marked READY_TO_APPLY.
4. Canonical Requisition Deduplication: Strips tracking queries and extracts portal-specific requisition IDs.
5. Observability: Every adapter run produces a typed SourceRunReport persisted to the database.
6. Sticky Status Integrity: Re-discovering an applied/approved/archived job never reverts status.
"""
from __future__ import annotations
import math
import re
import hashlib
import json
from datetime import datetime, date, timezone
from typing import Dict, Any, List, Optional, Tuple
from urllib.parse import urlsplit, urlunsplit, parse_qs, urlencode
from pydantic import BaseModel, Field

# Tracking query parameters to strip for canonical URLs
TRACKING_PARAMS = {
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
    "refid", "trackingid", "refcode", "midtoken", "trk", "fbclid", "gclid",
    "ref", "source", "origin", "context", "originalsubdomain", "position",
    "pagenum", "start", "currentjobid", "rcid"
}

def normalize_text(value: Any) -> Optional[str]:
    """Ensures missing/stub text stays None, never stringified 'None' or 'nan'."""
    if value is None:
        return None
    if isinstance(value, float) and (math.isnan(value) or not math.isfinite(value)):
        return None
    s = str(value).strip()
    if not s or s.lower() in {"none", "nan", "null", "<na>", "nat"}:
        return None
    return s

def clean_url(url: str) -> str:
    """Removes tracking query parameters, fragments, and trailing slashes for stable canonical identity."""
    if not url:
        return ""
    try:
        parts = urlsplit(url.strip())
        query_dict = parse_qs(parts.query, keep_blank_values=False)
        cleaned_query = {k: v for k, v in query_dict.items() if k.lower() not in TRACKING_PARAMS}
        # Reconstruct query preserving sorted keys for deterministic dedupe
        new_query = urlencode(sorted(cleaned_query.items()), doseq=True)
        path = parts.path.rstrip("/")
        return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), path, new_query, ""))
    except Exception:
        return url.strip()

def extract_canonical_requisition_id(portal: str, clean_u: str, company: str, title: str) -> Tuple[str, str]:
    r"""
    Extracts high-fidelity requisition IDs when available:
    - LinkedIn: /jobs/view/(\d+)
    - Naukri: -(\d+)(?:\?|$) or jobId query
    - Indeed: jk=([a-f0-9]+) or /viewjob/([a-f0-9]+)
    - Lever: jobs.lever.co/([^/]+)/([a-f0-9-]+)
    - Greenhouse: boards.greenhouse.io/([^/]+)/jobs/(\d+)
    - Ashby: jobs.ashbyhq.com/([^/]+)/([a-f0-9-]+)
    Returns: (canonical_req_id, job_id)
    """
    u_lower = clean_u.lower()
    norm_comp = re.sub(r"[^\w\s]", "", company.lower()).strip()
    norm_title = re.sub(r"[^\w\s]", "", title.lower()).strip()

    req_id = None
    # 1. LinkedIn
    m_li = re.search(r"linkedin\.com/jobs/view/(?:[^/?]*-)?(\d+)(?:[/?]|$)", u_lower)
    if m_li:
        req_id = f"linkedin:{m_li.group(1)}"

    # 2. Naukri
    if not req_id:
        m_nk = re.search(r"-(\d+)(?:\?|$)", u_lower)
        if m_nk and "naukri.com" in u_lower:
            req_id = f"naukri:{m_nk.group(1)}"

    # 3. Indeed
    if not req_id:
        m_ind = re.search(r"[?&]jk=([a-f0-9]+)", u_lower)
        if m_ind and "indeed.com" in u_lower:
            req_id = f"indeed:{m_ind.group(1)}"

    # 4. Lever
    if not req_id:
        m_lev = re.search(r"jobs\.lever\.co/([^/]+)/([a-f0-9-]+)", u_lower)
        if m_lev:
            req_id = f"lever:{m_lev.group(1)}:{m_lev.group(2)}"

    # 5. Greenhouse
    if not req_id:
        m_gh = re.search(r"(?:boards|job-boards)\.greenhouse\.io/([^/]+)/jobs/(\d+)", u_lower)
        if m_gh:
            req_id = f"greenhouse:{m_gh.group(1)}:{m_gh.group(2)}"

    # 6. Ashby
    if not req_id:
        m_ash = re.search(r"jobs\.ashbyhq\.com/([^/]+)/([a-f0-9-]+)", u_lower)
        if m_ash:
            req_id = f"ashby:{m_ash.group(1)}:{m_ash.group(2)}"

    # Fallback to normalized company + title + clean URL
    if not req_id:
        req_id = f"{norm_comp}::{norm_title}::{clean_u}"

    job_id = hashlib.md5(req_id.encode("utf-8")).hexdigest()[:16]
    return req_id, job_id

class RawLead(BaseModel):
    source: str
    source_url: str
    title: str
    company: str
    location: Optional[str] = None
    country: Optional[str] = "India"
    remote_type: Optional[str] = "unknown"
    description: Optional[str] = None
    posted_at: Optional[datetime] = None
    posted_at_precision: str = "unknown"  # "datetime", "date", "relative", "unknown"
    raw_snippet: Optional[str] = None
    evidence: Optional[Dict[str, Any]] = None
    lead_only: bool = False
    description_source: str = "snippet"  # "jobspy", "page_fetch", "snippet"
    experience_range_raw: Optional[str] = None

class SourceRunReport(BaseModel):
    run_id: str
    source: str
    machine: str = "pc"  # "pc" or "vm"
    query: Dict[str, Any] = Field(default_factory=dict)
    rows_returned: int = 0
    leads_ingested: int = 0
    needs_details_count: int = 0
    http_errors_count: int = 0
    error_text: Optional[str] = None
    duration_seconds: float = 0.0
    blocked: bool = False
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

class IngestResult(BaseModel):
    total_leads_processed: int
    staged_ready: int
    needs_details: int
    sticky_preserved: int
    reports: List[SourceRunReport] = Field(default_factory=list)

def ingest_leads(
    leads: List[RawLead],
    report: Optional[SourceRunReport] = None,
    db_session: Optional[Any] = None
) -> IngestResult:
    """
    Shared ingestion function for all leads.
    Guarantees no lead with <200 chars JD reaches READY_TO_APPLY.
    """
    from db.database import SessionLocal, JobPosting, upsert_job
    from modules.candidate import load_candidate_profile
    profile = load_candidate_profile()
    db = db_session if db_session else SessionLocal()
    staged_ready = 0
    needs_details = 0
    sticky_preserved = 0

    try:
        for lead in leads:
            title_clean = normalize_text(lead.title) or "AI Opportunity"
            company_clean = normalize_text(lead.company) or "Organization not stated"
            url_clean = clean_url(lead.source_url)
            desc_clean = normalize_text(lead.description)
            location_clean = normalize_text(lead.location) or "Location not stated"

            req_id, jid = extract_canonical_requisition_id(
                portal=lead.source,
                clean_u=url_clean,
                company=company_clean,
                title=title_clean
            )

            # Verification of real description
            has_full_jd = bool(desc_clean and len(desc_clean) >= 200)
            if not has_full_jd:
                status_to_assign = "NEEDS_DETAILS"
                lead_only_flag = True
                needs_details += 1
            else:
                status_to_assign = "DISCOVERED"
                lead_only_flag = False
                staged_ready += 1

            # Format posting date string preserving truth
            date_p_str = "Date Unknown"
            if lead.posted_at:
                if lead.posted_at_precision == "date":
                    date_p_str = lead.posted_at.strftime("%Y-%m-%d")
                else:
                    date_p_str = lead.posted_at.isoformat()

            # Compute content hash for auditability
            content_hash = hashlib.sha256((desc_clean or "").encode("utf-8")).hexdigest()

            # Check if job exists in ledger to protect sticky status
            from db.database import STICKY_STATUSES
            from modules.vacancy_contract import USER_DECISION_STATUSES
            existing = db.query(JobPosting).filter(JobPosting.job_id == jid).first()
            if existing and (existing.status in STICKY_STATUSES or (existing.decision_status or 'NONE') in USER_DECISION_STATUSES):
                sticky_preserved += 1
                status_to_assign = existing.status

            from modules.vacancy_identity import normalize_portal_name
            raw_portal = (lead.source.split(":")[-1] if ":" in lead.source else lead.source).strip()
            portal_label = normalize_portal_name(raw_portal) if raw_portal.lower() in {"linkedin", "indeed", "naukri", "lever", "greenhouse", "ashby", "remotive", "remoteok", "glassdoor"} else (raw_portal.capitalize() or "Unknown")

            record = {
                "job_id": jid,
                "title": title_clean,
                "company": company_clean,
                "location": location_clean,
                "job_url": url_clean,
                "portal": portal_label,
                "description": desc_clean or normalize_text(lead.raw_snippet) or "",
                "date_posted": date_p_str,
                "status": status_to_assign,
                "raw_snippet": lead.raw_snippet or "",
                "lead_only": lead_only_flag,
                "description_source": lead.description_source,
                "canonical_requisition_id": req_id,
                "content_hash": content_hash,
                "extractor_version": "ingest_v2",
                "experience_range_raw": lead.experience_range_raw,
                "evidence": lead.evidence or {},
                "country": lead.country or "Unknown",
                "remote_type": lead.remote_type or "unknown",
                "posted_at": lead.posted_at,
                "posted_at_precision": lead.posted_at_precision,
            }
            from modules.opportunity_policy import assess_opportunity, POLICY_VERSION
            from modules.candidate import profile_hash as compute_profile_hash
            from modules.job_serialization import json_object
            from modules.vacancy_contract import verification_status, utc_time, posting_fingerprint, policy_digest
            if existing:
                record['evidence'] = {**json_object(existing.evidence), **(lead.evidence or {})}
                if not lead.location: record['location'] = existing.location
                if not lead.country: record['country'] = existing.country
                if existing.decision_status and existing.decision_status != 'NONE':
                    record['decision_status'] = existing.decision_status
                if existing.application_status in {'APPLIED_CONFIRMED', 'CONFIRMED_SUBMITTED', 'SELF_REPORTED'}:
                    record['application_status'] = existing.application_status
            assessment_record = {**(existing.to_dict() if existing else {}), **record}
            if existing and len(existing.description or '') > len(record['description']):
                assessment_record['description'] = existing.description
                assessment_record['lead_only'] = existing.lead_only
                assessment_record['experience_range_raw'] = lead.experience_range_raw or existing.experience_range_raw
                record['experience_range_raw'] = assessment_record['experience_range_raw']
            verification = json_object(record['evidence'].get('verification'))
            record.update(availability_status=verification_status(assessment_record)[0],
                          availability_checked_at=utc_time(verification.get('checked_at')),
                          availability_expires_at=utc_time(verification.get('expires_at')))
            assessment_record.update(record)
            assessment = assess_opportunity(assessment_record, profile)
            assessment['profile_hash'] = compute_profile_hash(profile)[:16]
            assessment['content_hash'] = posting_fingerprint(assessment_record)
            assessment['policy_hash'] = policy_digest()
            assessment['matcher_version'] = POLICY_VERSION
            record.update(eligibility_status=assessment['status'], eligibility_reason=assessment['summary'],
                          matched_skills=assessment['matched_skills'], missing_skills=assessment['required_skill_gaps'],
                          visa_sponsorship=assessment['access']['visa_sponsorship'], visa_evidence=assessment['access']['quote'],
                          remote_type=assessment['access']['remote_type'],
                          track='india' if assessment['access']['remote_type'] == 'remote_india' or 'india' in location_clean.lower() else 'international' if assessment['access']['visa_sponsorship'] == 'YES' or assessment['access']['remote_type'] == 'remote_worldwide' else 'unknown')
            record['evidence'] = {**record['evidence'], 'assessment': assessment}
            upsert_job(record)

        if report:
            report.leads_ingested = len(leads)
            report.needs_details_count = needs_details
            # Persist report to database
            try:
                from db.database import SourceRunReportModel
                rep_model = SourceRunReportModel(
                    run_id=report.run_id,
                    source=report.source,
                    machine=report.machine,
                    query_json=json.dumps(report.query),
                    rows_returned=report.rows_returned,
                    leads_ingested=report.leads_ingested,
                    needs_details_count=report.needs_details_count,
                    http_errors_count=report.http_errors_count,
                    error_text=report.error_text,
                    duration_seconds=report.duration_seconds,
                    blocked=report.blocked,
                )
                db.add(rep_model)
                db.commit()
            except Exception as e_rep:
                print(f"[Ingest] Report persistence notice: {e_rep}")

    finally:
        if not db_session:
            db.close()

    return IngestResult(
        total_leads_processed=len(leads),
        staged_ready=staged_ready,
        needs_details=needs_details,
        sticky_preserved=sticky_preserved,
        reports=[report] if report else []
    )
