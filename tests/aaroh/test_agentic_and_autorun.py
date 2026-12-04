"""Tests for Agentic Playwright form crawler, continuous Auto-Run supervisor, and cloud/auth routes."""
from __future__ import annotations

import asyncio

from fastapi.testclient import TestClient

from aaroh.agentic_applier import ALLOW_AUTO_SUBMIT, build_agentic_candidate_context, plan_agentic_step
from aaroh.app import create_app
from aaroh.models import EligibilityBucket, NormalizedPosting, ProfileInput
from aaroh.storage import AarohLedger


def test_agentic_section_crawler_fills_profile_and_asked_questions():
    assert ALLOW_AUTO_SUBMIT is False
    ledger = AarohLedger(":memory:")
    profile = ProfileInput(
        resume_text="Built Multi-Agent RAG with LangGraph, FAISS, Qdrant, FastAPI, Python, and MCP.",
        roles=["Associate GenAI Engineer"],
        skills=["Python", "LangGraph", "RAG", "FAISS", "Qdrant", "FastAPI", "MCP"],
        locations=["Bengaluru"],
        max_experience_years=1.0,
        portfolio_projects=[
            {
                "name": "Artha Lens",
                "tech_stack": "LangGraph, FAISS, FastAPI, Python",
                "impact_summary": "11-agent financial research workflow with FAISS retrieval.",
            }
        ],
    )
    ledger.save_profile(profile)
    job = {
        "job_id": "greenhouse:aster:agentic-1",
        "title": "Associate GenAI Engineer",
        "company": "Aster AI",
        "description": "Build LangGraph RAG agents and FastAPI backends.",
        "breakdown": {
            "eligibility": EligibilityBucket.ELIGIBLE.value,
            "matched_skills": ["Python", "LangGraph", "RAG", "FastAPI"],
            "matching_projects": ["Artha Lens"],
            "tailored_pitch": "Built Artha Lens multi-agent LangGraph retrieval workflow.",
        },
    }
    ctx = build_agentic_candidate_context(ledger, job)

    distilled = [
        {"agent_id": "m-1", "tag": "input", "type": "text", "label": "First Name", "section": "Personal Info", "question_text": "First Name", "name": "first_name", "id": "first_name", "value": "", "is_required": True, "options": []},
        {"agent_id": "m-2", "tag": "input", "type": "email", "label": "Email", "section": "Personal Info", "question_text": "Email Address", "name": "email", "id": "email", "value": "", "is_required": True, "options": []},
        {"agent_id": "m-3", "tag": "input", "type": "file", "label": "Resume / CV", "section": "Documents", "question_text": "Upload Resume PDF", "name": "resume", "id": "resume", "value": "", "is_required": True, "options": []},
        {"agent_id": "m-4", "tag": "input", "type": "text", "label": "CGPA", "section": "Education", "question_text": "Undergraduate CGPA", "name": "cgpa", "id": "cgpa", "value": "", "is_required": False, "options": []},
        {"agent_id": "m-5", "tag": "select", "type": "select", "label": "Years of experience", "section": "Screening", "question_text": "Total years of experience", "name": "exp", "id": "exp", "value": "", "is_required": True, "options": [{"value": "0-1", "text": "0-1 years"}, {"value": "2-5", "text": "2-5 years"}]},
        {"agent_id": "m-6", "tag": "select", "type": "select", "label": "Do you require visa sponsorship?", "section": "Work Authorization", "question_text": "Require visa sponsorship in India?", "name": "visa", "id": "visa", "value": "", "is_required": True, "options": [{"value": "yes", "text": "Yes"}, {"value": "no", "text": "No"}]},
        {"agent_id": "m-7", "tag": "textarea", "type": "textarea", "label": "Describe your most relevant LangGraph or RAG project and architecture choices", "section": "Technical Questions", "question_text": "Describe your most relevant LangGraph or RAG project and architecture choices", "name": "custom_q1", "id": "custom_q1", "value": "", "is_required": True, "options": []},
        {"agent_id": "m-8", "tag": "button", "type": "submit", "label": "Submit Application", "section": "", "question_text": "", "name": "", "id": "submit_btn", "value": "", "is_required": False, "options": []},
    ]

    plan = asyncio.run(plan_agentic_step(distilled, ctx, ledger))
    assert plan["page_status"] == "needs_human_review"
    assert plan["submit_present"] is True
    # Submit button must NEVER be clicked
    assert all(act["agent_id"] != "m-8" for act in plan["actions"])

    by_id = {act["agent_id"]: act for act in plan["actions"]}
    assert by_id["m-1"]["value"] == "Anuj"
    assert "@" in by_id["m-2"]["value"]
    assert by_id["m-3"]["action_type"] == "upload_resume"
    assert "8.87" in by_id["m-4"]["value"]
    assert by_id["m-5"]["value"] == "0-1"
    assert by_id["m-6"]["value"] == "no"
    assert "Artha Lens" in by_id["m-7"]["value"] or "LangGraph" in by_id["m-7"]["value"]
    ledger.close()


def test_autorun_routes_loopback_guards_and_firebase_snapshot(tmp_path):
    app = create_app(db_path=tmp_path / "autorun_test.sqlite", demo=False, legacy_db_path=tmp_path / "missing.sqlite")
    with TestClient(app, base_url="http://127.0.0.1:8090") as client:
        st = client.get("/api/autorun/status")
        assert st.status_code == 200

        toggled = client.post("/api/autorun/toggle", json={"enabled": True}).json()
        assert toggled["enabled"] is True

        cfg = client.post("/api/autorun/configure", json={"interval_minutes": 60, "cities": ["Bengaluru", "Hyderabad"]}).json()
        assert cfg["interval_minutes"] == 60
        assert cfg["cities"] == ["Bengaluru", "Hyderabad"]

        # CORS allows configured Firebase Hosting origin, rejects arbitrary origin
        bad = client.post("/api/autorun/toggle", headers={"Origin": "https://attacker.invalid"}, json={"enabled": False})
        assert bad.status_code == 403

        fb_ok = client.post("/api/autorun/toggle", headers={"Origin": "https://autoapply-jobs.web.app"}, json={"enabled": False})
        assert fb_ok.status_code == 200
        assert fb_ok.json()["enabled"] is False

        # Forwarded remote requests without bearer token must be rejected
        spoofed = client.get("/api/autorun/status", headers={"X-Forwarded-For": "203.0.113.9"})
        assert spoofed.status_code == 401

        # Loopback-only guard blocks forwarded Chrome automation / HR send even with valid origin
        blocked_apply = client.post(
            "/api/agentic-apply/run",
            headers={"X-Forwarded-For": "203.0.113.9", "Origin": "https://autoapply-jobs.web.app"},
            json={"url": "https://jobs.lever.co/example/1"},
        )
        assert blocked_apply.status_code == 401

        # Non-URL or traversal screenshot paths rejected cleanly
        assert client.get("/api/agentic-apply/screenshot/../../etc/passwd").status_code == 404
        assert client.post("/api/agentic-apply/run", json={"url": "javascript:alert(1)"}).status_code == 400


def test_public_feed_resume_match_and_agentic_crawl(tmp_path, monkeypatch):
    from aaroh.models import ApplyUrlVerificationStatus, ListingVerificationStatus

    app = create_app(db_path=tmp_path / "pub_test.sqlite", demo=False, legacy_db_path=tmp_path / "missing.sqlite")
    ledger: AarohLedger = app.state.ledger
    ledger.save_profile(ProfileInput(roles=["AI Engineer"], skills=["Python", "LangGraph"], locations=["Bengaluru"], max_experience_years=1.0))
    ledger.upsert_jobs_direct([
        NormalizedPosting(
            job_id="crawl:genai-fresher",
            source_id="feed:arbeitnow",
            company_id="co-aster",
            company="Aster AI",
            company_domain="aster.ai",
            title="Associate GenAI Engineer (Fresher)",
            location="Bengaluru",
            work_mode="hybrid",
            experience_min_years=0.0,
            experience_max_years=1.0,
            experience_raw="0-1 years",
            description="Build Python, LangGraph, RAG pipelines and FastAPI MCP servers for freshers.",
            official_apply_url="https://jobs.lever.co/aster/genai-fresher",
            source_url="https://jobs.lever.co/aster/genai-fresher",
            listing_verification=ListingVerificationStatus.VERIFIED_OPEN,
            apply_url_verification=ApplyUrlVerificationStatus.PORTAL_IMPORT,
        ),
        NormalizedPosting(
            job_id="crawl:senior-java",
            source_id="feed:arbeitnow",
            company_id="co-mega",
            company="MegaCorp",
            company_domain="megacorp.com",
            title="Senior Principal Java Architect",
            location="Chennai",
            work_mode="onsite",
            experience_min_years=8.0,
            experience_max_years=12.0,
            experience_raw="8+ years",
            description="Java Spring Boot Microservices Oracle DB architecture.",
            official_apply_url="https://megacorp.com/careers/java-arch",
            source_url="https://megacorp.com/careers/java-arch",
            listing_verification=ListingVerificationStatus.VERIFIED_OPEN,
            apply_url_verification=ApplyUrlVerificationStatus.PORTAL_IMPORT,
        ),
    ])

    class _FakeResp:
        def __init__(self, status_code: int, text: str = "", json_data: dict | None = None):
            self.status_code = status_code
            self.text = text
            self._json = json_data

        def json(self):
            return self._json or {}

    async def _fake_public_get(url: str, timeout: float = 12.0):
        html = (
            "<form><label for='q1'>Full Name</label><input id='q1' name='name' type='text'/>"
            "<label for='q2'>Describe your LangGraph or RAG project</label><textarea id='q2' name='q2'></textarea></form>"
        )
        return _FakeResp(200, text=html)

    monkeypatch.setattr("aaroh.agentic_applier.safe_public_get", _fake_public_get)

    with TestClient(app, base_url="http://127.0.0.1:8090") as client:
        feed = client.get("/api/public/feed", headers={"X-Forwarded-For": "203.0.113.9"})
        assert feed.status_code == 200
        assert len(feed.json()["v2_jobs"]) >= 1

        resume_txt = b"Anuj Kesharwani\nB.Tech 2025 Fresher\nSkills: Python, LangGraph, RAG, FastAPI, MCP, FAISS\nProject: Artha Lens Multi-Agent"
        matched = client.post(
            "/api/resume/match",
            headers={"X-Forwarded-For": "203.0.113.9", "Origin": "https://autoapply-jobs.web.app"},
            files={"file": ("resume.txt", resume_txt, "text/plain")},
            data={"persist": "true", "fresher_only": "true", "limit": "20"},
        )
        assert matched.status_code == 200
        body = matched.json()
        assert body["detected_profile"]["persisted"] is False
        assert "python" in [s.lower() for s in body["detected_profile"]["skills"]]
        assert body["items"][0]["job_id"] == "crawl:genai-fresher"

        crawled = client.post(
            "/api/agentic-apply/crawl",
            headers={"X-Forwarded-For": "203.0.113.9", "Origin": "https://autoapply-jobs.web.app"},
            json={"job_id": "crawl:genai-fresher", "url": "https://jobs.lever.co/aster/genai-fresher", "title": "Associate GenAI Engineer", "company": "Aster AI"},
        )
        assert crawled.status_code == 200
        cdata = crawled.json()
        assert cdata["allow_auto_submit"] is False
        assert cdata["filled_count"] >= 1


def test_multi_source_crawler_persists_and_scores_offline(monkeypatch):
    from aaroh import multi_source_crawler as msc

    class _FakeFeedResp:
        def __init__(self, status_code: int, payload: dict):
            self.status_code = status_code
            self._payload = payload

        def json(self):
            return self._payload

    async def _fake_feed_get(url: str, timeout: float = 12.0):
        if "arbeitnow" in url:
            return _FakeFeedResp(200, {"data": [{"company_name": "Krutrim", "title": "GenAI Intern", "location": "Bengaluru", "remote": False, "url": "https://krutrim.com/careers/genai-intern", "description": "Python LangGraph RAG intern 0-1 years"}]})
        return _FakeFeedResp(404, {})

    async def _empty_boards(cities):
        return []

    monkeypatch.setattr(msc, "safe_public_get", _fake_feed_get)
    monkeypatch.setattr(msc, "_fetch_ddg_and_org_boards", _empty_boards)

    ledger = AarohLedger(":memory:")
    prof = ProfileInput(roles=["GenAI Intern"], skills=["Python", "LangGraph", "RAG"], locations=["Bengaluru"], max_experience_years=1.0)
    ledger.save_profile(prof)
    res = asyncio.run(msc.crawl_all_sources(ledger, prof, cities=["Bengaluru"]))
    assert res["crawled_total"] == 1
    jobs = ledger.list_jobs_with_details()
    assert len(jobs) == 1
    assert jobs[0]["breakdown"]["fresher_fit"] in {"fresher_match", "undisclosed"}
    ledger.close()
