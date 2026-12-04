import pytest
import sqlite3
import hashlib
from datetime import datetime
from modules.ingest import normalize_text, clean_url, extract_canonical_requisition_id, RawLead, SourceRunReport, ingest_leads

def test_normalize_text():
    assert normalize_text(None) is None
    assert normalize_text(float("nan")) is None
    assert normalize_text("nan") is None
    assert normalize_text("None") is None
    assert normalize_text("null") is None
    assert normalize_text("  ") is None
    assert normalize_text("Generative AI") == "Generative AI"

def test_clean_url_strips_tracking():
    raw_1 = "https://www.linkedin.com/jobs/view/4483332828?utm_source=share&utm_medium=member_desktop&refId=abc123"
    raw_2 = "https://www.linkedin.com/jobs/view/4483332828?trackingId=xyz789&trk=public_jobs"
    cleaned_1 = clean_url(raw_1)
    cleaned_2 = clean_url(raw_2)
    assert cleaned_1 == "https://www.linkedin.com/jobs/view/4483332828"
    assert cleaned_2 == "https://www.linkedin.com/jobs/view/4483332828"

def test_canonical_requisition_id_stability():
    u1 = "https://www.linkedin.com/jobs/view/4483332828?refId=123"
    u2 = "https://www.linkedin.com/jobs/view/4483332828?trk=abc"
    req_1, jid_1 = extract_canonical_requisition_id("linkedin", clean_url(u1), "Digitals AI", "Generative AI Engineer")
    req_2, jid_2 = extract_canonical_requisition_id("linkedin", clean_url(u2), "Digitals AI", "Generative AI Engineer")
    assert req_1 == "linkedin:4483332828"
    assert req_1 == req_2
    assert jid_1 == jid_2

def test_stub_description_routes_to_needs_details():
    lead = RawLead(
        source="jobspy:linkedin",
        source_url="https://www.linkedin.com/jobs/view/999000111",
        title="AI Engineer",
        company="Startup AI",
        description="Short description",  # < 200 chars
        lead_only=True
    )
    res = ingest_leads([lead])
    assert res.total_leads_processed == 1
    assert res.needs_details == 1
    
    from db.database import get_job_by_id
    _, jid = extract_canonical_requisition_id("linkedin", clean_url(lead.source_url), lead.company, lead.title)
    stored = get_job_by_id(jid)
    assert stored is not None
    assert stored["status"] == "NEEDS_DETAILS"
    assert stored["lead_only"] is True

def test_sticky_status_preservation_on_rediscovery():
    from db.database import SessionLocal, JobPosting, update_job_status
    
    # Create initial lead with full JD
    full_text = "We are seeking a junior AI engineer with Python and PyTorch skills. " * 10
    lead = RawLead(
        source="jobspy:indeed",
        source_url="https://in.indeed.com/viewjob?jk=feedbeef001",
        title="AI Agent Engineer",
        company="Agentic Systems",
        description=full_text,
        lead_only=False
    )
    ingest_leads([lead])
    
    _, jid = extract_canonical_requisition_id("indeed", clean_url(lead.source_url), lead.company, lead.title)
    
    # User approves application
    update_job_status(jid, "APPROVED_BY_USER")
    
    # Subsequent scout rediscovers the same requisition with only a snippet
    rediscovered_lead = RawLead(
        source="dork:indeed",
        source_url="https://in.indeed.com/viewjob?jk=feedbeef001&utm_campaign=daily",
        title="AI Agent Engineer",
        company="Agentic Systems",
        description=None,  # No description on rediscover
        raw_snippet="Snippet only",
        lead_only=True
    )
    res = ingest_leads([rediscovered_lead])
    
    # Status MUST remain APPROVED_BY_USER (sticky), never reverted to NEEDS_DETAILS or DISCOVERED
    from db.database import get_job_by_id
    stored = get_job_by_id(jid)
    assert stored["status"] == "APPROVED_BY_USER"
    assert res.sticky_preserved >= 1
    # Full description must NOT have been downgraded
    assert len(stored["description"]) >= 200

def test_source_run_report_captures_errors_gracefully():
    rep = SourceRunReport(
        run_id="test_run_1",
        source="test_adapter",
        machine="pc",
        query={"search_term": "LLM Engineer"},
        rows_returned=0,
        http_errors_count=1,
        error_text="Simulated RateLimit 429",
        duration_seconds=1.2,
        blocked=True
    )
    res = ingest_leads([], report=rep)
    assert len(res.reports) == 1
    assert res.reports[0].blocked is True
    assert res.reports[0].error_text == "Simulated RateLimit 429"
