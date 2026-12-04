import pytest
from modules.job_policy import parse_structured_experience_range, eligibility, freshness_points
from modules.ingest import RawLead, extract_canonical_requisition_id, clean_url, ingest_leads
from db.database import get_job_by_id

def test_parse_structured_experience_range():
    assert parse_structured_experience_range("0-1 Yrs") == (0.0, 1.0)
    assert parse_structured_experience_range("0-2 Yrs") == (0.0, 2.0)
    assert parse_structured_experience_range("8-12 Yrs") == (8.0, 12.0)
    assert parse_structured_experience_range("4 to 8 years") == (4.0, 8.0)
    assert parse_structured_experience_range("Fresher") == (0.0, 1.0)
    assert parse_structured_experience_range("3+ Yrs") == (3.0, 3.0)
    assert parse_structured_experience_range(None) == (None, None)
    assert parse_structured_experience_range("nan") == (None, None)

def test_naukri_senior_role_hard_rejected_by_structured_range():
    profile = {"core_skills": ["Python", "Generative AI"]}
    job = {
        "title": "Generative AI Engineer",
        "description": "Building LLM agents with Python and LangGraph.",
        "job_url": "https://www.naukri.com/job-listings-genai-123456",
        "experience_range_raw": "8-12 Yrs"
    }
    is_elig, reason, min_yrs = eligibility(job, profile)
    assert is_elig is False
    assert "8-12 Yrs" in reason
    assert min_yrs == 8.0

def test_naukri_fresher_role_accepted_by_structured_range():
    profile = {"core_skills": ["Python", "Generative AI"]}
    job = {
        "title": "Generative AI Developer (Fresher To 1 Year)",
        "description": "Great opportunity for freshers to build LangGraph and LLM pipelines with Python. " * 4,
        "location": "Hyderabad, India",
        "job_url": "https://www.naukri.com/job-listings-genai-fresher-123457",
        "experience_range_raw": "0-1 Yrs"
    }
    is_elig, reason, min_yrs = eligibility(job, profile)
    assert is_elig is True
    assert "0-1 Yrs" in reason

def test_prose_mandatory_minimum_not_bypassed_by_mentor_clause():
    profile = {"core_skills": ["Python", "Generative AI"]}
    job = {
        "title": "Junior AI Engineer",
        "description": "Minimum 5 years of Python experience required. You will mentor interns.",
        "job_url": "https://www.naukri.com/job-listings-mentor-123458"
    }
    is_elig, reason, min_yrs = eligibility(job, profile)
    assert is_elig is False
    assert "5" in reason

def test_unknown_date_gets_zero_freshness():
    assert freshness_points(None) == 0.0
    assert freshness_points("nan") == 0.0
    assert freshness_points("None") == 0.0

def test_naukri_canonical_requisition_id():
    u = "https://www.naukri.com/job-listings-generative-ai-engineer-threatxintel-chennai-4-to-8-years-190926015820?utm_source=share"
    req_id, jid = extract_canonical_requisition_id("naukri", clean_url(u), "Threatxintel", "Generative AI Engineer")
    assert req_id == "naukri:190926015820"
