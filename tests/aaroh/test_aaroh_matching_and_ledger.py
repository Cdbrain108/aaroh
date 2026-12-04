"""Tests for deterministic eligibility, scoring, monotonic snapshots, and tracker durability."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from aaroh.ats_adapters import extract_experience_bounds, parse_board
from aaroh.matching import evaluate_posting, sort_ranked_jobs
from aaroh.models import EligibilityBucket, NormalizedPosting, ProfileInput, TrackerStatus
from aaroh.storage import AarohLedger


def _iso_hours_ago(hours: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(hours=hours)).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _posting(**overrides) -> NormalizedPosting:
    base = dict(
        job_id="greenhouse:aster:1",
        source_id="greenhouse:aster",
        company_id="co-aster",
        company="Aster AI",
        title="Associate AI Engineer",
        location="Bengaluru, India",
        work_mode="hybrid",
        description="0-1 years experience. Build Python, FastAPI, RAG, and LangGraph systems.",
        official_apply_url="https://job-boards.greenhouse.io/aster/jobs/1",
        posted_at=_iso_hours_ago(20),
        posted_at_precision="exact",
        experience_min_years=0.0,
        experience_max_years=1.0,
    )
    base.update(overrides)
    return NormalizedPosting(**base)


def test_bengaluru_bangalore_alias_and_us_remote_exclusion():
    profile = ProfileInput(
        resume_text="Built Python FastAPI and LangGraph RAG pipelines.",
        roles=["AI Engineer", "Associate AI Engineer"],
        skills=["Python", "FastAPI", "LangGraph", "RAG"],
        locations=["Bengaluru"],
        workplace="any",
        max_experience_years=1.0,
    )
    blr = evaluate_posting(_posting(location="Bangalore, Karnataka"), profile)
    assert blr.eligibility == EligibilityBucket.ELIGIBLE
    assert blr.location_verdict == "matches"
    assert blr.recency_bucket == "priority_72h"
    assert blr.score >= 85

    us_anywhere = evaluate_posting(_posting(job_id="j2", location="Remote, anywhere in the US"), profile)
    assert us_anywhere.eligibility == EligibilityBucket.INELIGIBLE
    assert us_anywhere.location_verdict == "mismatch"
    assert us_anywhere.score == 0

    remote_unspec = evaluate_posting(_posting(job_id="j3", location="Remote", work_mode="remote"), profile)
    assert remote_unspec.eligibility == EligibilityBucket.REVIEW_NEEDED
    assert any("Remote country scope" in u for u in remote_unspec.unknowns)


def test_experience_pay_and_priority_72h_sorting():
    profile = ProfileInput(
        resume_text="Python FastAPI PyTorch.",
        roles=["AI Engineer"],
        skills=["Python", "FastAPI", "PyTorch"],
        locations=["India"],
        minimum_pay=1_000_000,
        currency="INR",
        max_experience_years=1.0,
    )
    senior = evaluate_posting(_posting(title="Staff AI Engineer", experience_min_years=6.0), profile)
    assert senior.eligibility == EligibilityBucket.INELIGIBLE

    hourly = evaluate_posting(_posting(pay_min=500, pay_max=800, pay_currency="INR", pay_period="hour"), profile)
    assert hourly.pay_verdict == "unknown"
    assert hourly.eligibility == EligibilityBucket.REVIEW_NEEDED

    overlap = evaluate_posting(_posting(pay_min=800_000, pay_max=1_200_000, pay_currency="INR", pay_period="year"), profile)
    assert overlap.pay_verdict == "range-overlaps"
    assert overlap.eligibility == EligibilityBucket.REVIEW_NEEDED

    meets_72h = evaluate_posting(_posting(posted_at=_iso_hours_ago(24), pay_min=1_100_000, pay_max=1_500_000, pay_currency="INR", pay_period="year"), profile)
    meets_5d = evaluate_posting(_posting(job_id="j5d", posted_at=_iso_hours_ago(120), pay_min=1_100_000, pay_max=1_500_000, pay_currency="INR", pay_period="year"), profile)
    assert meets_72h.eligibility == EligibilityBucket.ELIGIBLE
    assert meets_5d.eligibility == EligibilityBucket.ELIGIBLE

    sorted_rows = sort_ranked_jobs([
        {"job_id": "j5d", "title": "Associate AI Engineer", "active": True, "match_eligibility": "eligible", "match_score": meets_5d.score, "breakdown": meets_5d.model_dump()},
        {"job_id": "j72", "title": "Associate AI Engineer", "active": True, "match_eligibility": "eligible", "match_score": meets_72h.score, "breakdown": meets_72h.model_dump()},
    ])
    assert sorted_rows[0]["job_id"] == "j72"


def test_parse_board_rejects_bad_urls():
    assert parse_board("https://job-boards.greenhouse.io/acme/jobs/15")["key"] == "greenhouse:acme"
    assert parse_board("https://jobs.eu.lever.co/acme")["key"] == "lever-eu:acme"
    assert parse_board("https://jobs.ashbyhq.com/sarvam")["key"] == "ashby:sarvam"
    for bad in ("https://user@jobs.lever.co/acme", "https://example.com/acme", "http://jobs.lever.co/acme"):
        try:
            parse_board(bad)
            raise AssertionError(f"Expected ValueError for {bad}")
        except ValueError:
            pass


def test_ledger_monotonic_snapshots_partial_preservation_and_sticky_tracker():
    ledger = AarohLedger(":memory:")
    p1 = _posting(job_id="greenhouse:aster:1", title="AI Engineer v1")
    seq_old = ledger.next_scan_seq()
    seq_new = ledger.next_scan_seq()

    # Newer scan writes v2 first
    ledger.record_source_result(
        source_id="greenhouse:aster", company_id="co-aster", provider="greenhouse", board_slug="aster",
        kind="ats", run_id="r2", scan_seq=seq_new,
        postings=[_posting(job_id="greenhouse:aster:1", title="AI Engineer v2")], completeness="complete",
    )
    # Stale older scan completes out of order -> ignored!
    res = ledger.record_source_result(
        source_id="greenhouse:aster", company_id="co-aster", provider="greenhouse", board_slug="aster",
        kind="ats", run_id="r1", scan_seq=seq_old, postings=[p1], completeness="complete",
    )
    assert res["ignored_stale"] is True
    assert ledger.get_job_detail("greenhouse:aster:1")["title"] == "AI Engineer v2"

    # Candidate marks Applied
    ledger.set_tracker_status("greenhouse:aster:1", TrackerStatus.APPLIED, note="Submitted directly")

    # Partial failure leaves job active with stale_partial (does not falsely close!)
    seq3 = ledger.next_scan_seq()
    ledger.record_source_result(
        source_id="greenhouse:aster", company_id="co-aster", provider="greenhouse", board_slug="aster",
        kind="ats", run_id="r3", scan_seq=seq3, postings=None, completeness="partial", error="HTTP 503",
    )
    j = ledger.get_job_detail("greenhouse:aster:1")
    assert j["active"] is True
    assert j["listing_verification"] == "stale_partial"
    assert j["tracker_status"] == "applied"

    # Complete empty snapshot closes posting, STILL preserving tracker_status == applied!
    seq4 = ledger.next_scan_seq()
    ledger.record_source_result(
        source_id="greenhouse:aster", company_id="co-aster", provider="greenhouse", board_slug="aster",
        kind="ats", run_id="r4", scan_seq=seq4, postings=[], completeness="complete",
    )
    j2 = ledger.get_job_detail("greenhouse:aster:1")
    assert j2["active"] is False
    assert j2["listing_verification"] == "closed"
    assert j2["tracker_status"] == "applied"
    assert j2["tracker_note"] == "Submitted directly"
    ledger.close()


def test_deep_jd_experience_extraction_ignores_company_age_and_scores_similarity():
    profile = ProfileInput(
        resume_text="Built Multi-Agent RAG with LangGraph, FAISS, Qdrant, FastAPI, Python, and MCP.",
        roles=["Associate GenAI Engineer", "AI Engineer"],
        skills=["Python", "FastAPI", "LangGraph", "RAG", "FAISS", "Qdrant", "MCP"],
        locations=["Bengaluru"],
        workplace="any",
        max_experience_years=1.0,
        portfolio_projects=[
            {
                "name": "Artha Lens",
                "tech_stack": "LangGraph, FAISS, FastAPI, Python",
                "impact_summary": "Agentic retrieval QA workflow",
            }
        ],
    )

    fresher_jd = (
        "Founded 12 years ago, our engineering org brings 15+ years of enterprise heritage.\n"
        "Requirements: 0-1 years of hands-on experience building LangGraph agentic RAG workflows, "
        "FAISS vector search, FastAPI services, and MCP integrations in Python."
    )
    exp_min, exp_max, quote = extract_experience_bounds(fresher_jd)
    assert exp_min == 0.0
    assert exp_max == 1.0
    assert "0-1" in (quote or "")

    high_fit = evaluate_posting(
        _posting(
            job_id="greenhouse:aster:high",
            experience_min_years=None,
            experience_max_years=None,
            description=fresher_jd,
        ),
        profile,
    )
    low_fit = evaluate_posting(
        _posting(
            job_id="greenhouse:aster:low",
            title="Python Support Analyst",
            experience_min_years=0.0,
            experience_max_years=1.0,
            description="0-1 years experience answering internal Python automation tickets and spreadsheets.",
        ),
        profile,
    )
    hidden_senior = evaluate_posting(
        _posting(
            job_id="greenhouse:aster:senior",
            title="AI Engineer",
            experience_min_years=None,
            experience_max_years=None,
            description="Founded 10 years ago. Minimum 3+ years of production ML and Kubernetes experience required.",
        ),
        profile,
    )

    assert high_fit.fresher_fit == "fresher_match"
    assert high_fit.eligibility != EligibilityBucket.INELIGIBLE
    assert high_fit.similarity_score >= 60.0
    assert low_fit.similarity_score <= 45.0
    assert high_fit.similarity_score > low_fit.similarity_score
    assert len(high_fit.jd_highlights) >= 1

    assert hidden_senior.fresher_fit == "experienced_only"
    assert hidden_senior.eligibility == EligibilityBucket.INELIGIBLE
    assert "3+" in (hidden_senior.jd_experience_evidence or "")

    ranked = sort_ranked_jobs(
        [
            {"job_id": "low", "title": "Python Support Analyst", "active": True, "match_eligibility": low_fit.eligibility.value, "match_score": low_fit.score, "breakdown": low_fit.model_dump()},
            {"job_id": "high", "title": "Associate AI Engineer", "active": True, "match_eligibility": high_fit.eligibility.value, "match_score": high_fit.score, "breakdown": high_fit.model_dump()},
        ],
        sort_by="similarity",
    )
    assert ranked[0]["job_id"] == "high"


def test_deep_jd_experience_extraction_ignores_company_age_and_scores_similarity():
    from aaroh.ats_adapters import extract_experience_bounds

    profile = ProfileInput(
        resume_text="Built multi-agent LangGraph RAG systems using FAISS, Qdrant, FastAPI, and Python.",
        roles=["AI Engineer", "Associate GenAI Engineer"],
        skills=["Python", "FastAPI", "LangGraph", "RAG", "FAISS", "Qdrant"],
        locations=["Bengaluru"],
        workplace="any",
        max_experience_years=1.0,
        portfolio_projects=[{
            "name": "Artha Lens",
            "tech_stack": "LangGraph FAISS FastAPI Python",
            "impact_summary": "Hybrid financial RAG and citation engine.",
        }],
    )
    high_desc = (
        "Founded 12 years ago, our engineering group has 15+ years of enterprise heritage.\n"
        "Role Requirements:\n"
        "- 0-1 years of experience building Python, FastAPI, LangGraph, FAISS retrieval, and RAG workflows.\n"
        "- Strong grasp of vector search with Qdrant."
    )
    assert extract_experience_bounds(high_desc)[:2] == (0.0, 1.0)

    high_post = _posting(
        job_id="j-high",
        title="Associate GenAI Engineer",
        description=high_desc,
        experience_min_years=None,
        experience_max_years=None,
    )
    low_post = _posting(
        job_id="j-low",
        title="Software Engineer",
        description="0-1 years experience writing internal spreadsheets and general web templates in Python.",
        experience_min_years=0.0,
        experience_max_years=1.0,
    )
    hidden_senior_post = _posting(
        job_id="j-exp",
        title="AI Engineer",
        description="Join our AI team. Candidates need 3+ years of production ML and Kubernetes experience.",
        experience_min_years=None,
        experience_max_years=None,
    )

    bd_high = evaluate_posting(high_post, profile)
    bd_low = evaluate_posting(low_post, profile)
    bd_exp = evaluate_posting(hidden_senior_post, profile)

    assert bd_high.fresher_fit == "fresher_match"
    assert bd_high.similarity_score > bd_low.similarity_score
    assert len(bd_high.jd_highlights) >= 1
    assert bd_exp.fresher_fit == "experienced_only"
    assert bd_exp.eligibility == EligibilityBucket.INELIGIBLE
    assert "3+ years" in (bd_exp.jd_experience_evidence or "").lower()

    ranked = sort_ranked_jobs(
        [
            {"job_id": "j-low", "title": low_post.title, "active": True, "match_eligibility": bd_low.eligibility.value, "match_score": bd_low.score, "breakdown": bd_low.model_dump()},
            {"job_id": "j-high", "title": high_post.title, "active": True, "match_eligibility": bd_high.eligibility.value, "match_score": bd_high.score, "breakdown": bd_high.model_dump()},
        ],
        sort_by="similarity",
    )
    assert ranked[0]["job_id"] == "j-high"
