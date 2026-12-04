"""Tests for resume extraction (PDF/DOCX/TXT/MD), URL/SSRF safety, and spreadsheet neutralization."""
from __future__ import annotations

from pathlib import Path

import pytest

from aaroh.resume import build_profile_draft_from_resume, extract_resume_text, extract_skills_from_resume
from aaroh.safety import canonicalize_url, is_public_http_url, neutralize_spreadsheet_cell, redact_secrets

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def test_extracts_txt_pdf_and_docx_fixtures():
    assert extract_resume_text("cv.TXT", b"  Build Python APIs. \n") == "Build Python APIs."
    for ext in ("pdf", "docx"):
        raw = (FIXTURES / f"sample-resume.{ext}").read_bytes()
        text = extract_resume_text(f"sample-resume.{ext}", raw)
        assert "Built Python APIs and Docker tooling." in text
        draft = build_profile_draft_from_resume(text)
        assert "Python" in draft["extracted_skills"]
        assert "Docker" in draft["extracted_skills"]
        assert draft["cited_snippets"]


def test_rejects_bad_resume_uploads():
    with pytest.raises(ValueError, match="PDF, DOCX, TXT"):
        extract_resume_text("avatar.png", b"PNG")
    with pytest.raises(ValueError, match="No readable text"):
        extract_resume_text("empty.md", b"   \n\t  ")
    with pytest.raises(ValueError, match="5 MB"):
        extract_resume_text("huge.txt", b"x" * 5_000_001)


def test_skill_extraction_avoids_substrings():
    skills = extract_skills_from_resume("Experience with C++, Python, and Java.")
    assert "C++" in skills
    assert "Python" in skills
    assert "JavaScript" not in skills


def test_public_url_ssrf_and_canonicalization():
    assert is_public_http_url("https://boards.greenhouse.io/aster-ai/jobs/1", https_only=True)
    assert not is_public_http_url("http://127.0.0.1:8080/admin")
    assert not is_public_http_url("http://169.254.169.254/latest/meta-data")
    assert not is_public_http_url("https://user@jobs.lever.co/acme")
    assert not is_public_http_url("javascript:alert(1)", https_only=True)
    assert not is_public_http_url("http://internal.localhost/jobs")

    cleaned = canonicalize_url("https://www.naukri.com/job-123/?utm_source=alert&fbclid=xyz&page=2")
    assert cleaned == "https://naukri.com/job-123?page=2"


def test_spreadsheet_neutralization_and_redaction():
    assert neutralize_spreadsheet_cell("=CMD|'/C calc'!A0") == "'=CMD|'/C calc'!A0"
    assert neutralize_spreadsheet_cell("+1+1") == "'+1+1"
    assert neutralize_spreadsheet_cell("-100") == "'-100"
    assert neutralize_spreadsheet_cell("@SUM(A1:A2)") == "'@SUM(A1:A2)"
    assert neutralize_spreadsheet_cell("\t=1+1") == "'\t=1+1"
    assert neutralize_spreadsheet_cell("Normal Title") == "Normal Title"

    redacted = redact_secrets("Authorization: Bearer sk-secret1234567890 key=tvly-abcdef12345678")
    assert "secret1234567890" not in redacted
    assert "abcdef12345678" not in redacted
