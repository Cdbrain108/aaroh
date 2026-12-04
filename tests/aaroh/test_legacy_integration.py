"""Integration tests for unified legacy Job_MCP/AutoApply + Aaroh v2 capabilities."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from aaroh.app import create_app
from aaroh.legacy_bridge import build_original_aaroh_profile, load_env_safely
from aaroh.matching import evaluate_posting
from aaroh.models import NormalizedPosting


def _seed_temp_legacy_sqlite(db_path: Path) -> None:
    now = datetime.now(timezone.utc)
    start_iso = (now + timedelta(days=2)).replace(microsecond=0).isoformat()
    end_iso = (now + timedelta(days=3)).replace(microsecond=0).isoformat()
    exp_iso = (now + timedelta(hours=12)).replace(microsecond=0).isoformat()

    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE jobs_ledger (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            job_id TEXT UNIQUE,
            title TEXT,
            company TEXT,
            location TEXT,
            job_url TEXT,
            portal TEXT,
            description TEXT,
            selection_score REAL,
            matching_projects TEXT,
            tailored_pitch TEXT,
            missing_skills TEXT,
            crackability TEXT,
            status TEXT,
            eligibility_status TEXT,
            availability_status TEXT,
            decision_status TEXT,
            application_status TEXT,
            remote_type TEXT,
            visa_sponsorship TEXT,
            track TEXT,
            posted_at TEXT,
            date_posted TEXT,
            eligibility_reason TEXT,
            experience_range_raw TEXT,
            availability_checked_at TEXT,
            availability_expires_at TEXT
        );
        CREATE TABLE walkin_drives (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            drive_id TEXT UNIQUE,
            company TEXT,
            role_title TEXT,
            experience_required TEXT,
            eligible_batches TEXT,
            drive_dates TEXT,
            reporting_time TEXT,
            venue_address TEXT,
            landmark TEXT,
            city TEXT,
            maps_url TEXT,
            skills_required TEXT,
            documents_required TEXT,
            salary_or_stipend TEXT,
            registration_url TEXT,
            source_platform TEXT,
            source_url TEXT,
            verified_status TEXT,
            notes TEXT,
            created_at TEXT,
            updated_at TEXT,
            starts_at TEXT,
            ends_at TEXT,
            event_timezone TEXT,
            checked_at TEXT,
            expires_at TEXT,
            evidence TEXT,
            eligibility_status TEXT
        );
        CREATE TABLE hr_outreach (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            job_id TEXT,
            company TEXT,
            recruiter_name TEXT,
            email TEXT,
            verification_status TEXT,
            email_subject TEXT,
            email_body TEXT,
            status TEXT,
            created_at TEXT
        );
        CREATE TABLE application_sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT UNIQUE,
            job_id TEXT,
            status TEXT,
            event_log TEXT,
            created_at TEXT,
            updated_at TEXT
        );
        """
    )
    rows = [
        (
            "leg-blr-1", "Associate GenAI Engineer", "Aster Bengaluru", "Bengaluru, India",
            "https://jobs.lever.co/gushwork/111", "Lever",
            "Build LangGraph, FAISS retrieval, and FastAPI services for AI agents. 0-1 years.",
            91.0, json.dumps(["Artha Lens"]), "Built multi-agent LangGraph system.", "[]",
            "PERFECTLY_CRACKABLE", "READY_TO_APPLY", "ELIGIBLE", "OPEN", "APPROVED", "NOT_APPLIED",
            "hybrid", "UNKNOWN", "india", start_iso, start_iso, "Eligible 0-1 yr", "0-1 years", start_iso, exp_iso,
        ),
        (
            "leg-rem-1", "Remote AI Engineer India", "RemCo", "Remote, India",
            "https://example.org/jobs/remote-ai", "Remotive",
            "Python RAG and Qdrant pipeline.", 84.0, "[]", "Strong RAG match.", "[]",
            "CRACKABLE_WITH_PREP", "DISCOVERED", "ELIGIBLE", "OPEN", "NONE", "NOT_APPLIED",
            "remote_india", "UNKNOWN", "india", start_iso, start_iso, "Remote India", "0-1 years", start_iso, exp_iso,
        ),
        (
            "leg-intl-1", "Visa Sponsored ML Research Associate", "EuroLab", "Berlin, Germany",
            "https://example.org/jobs/eu-ml", "Direct",
            "LoRA fine-tuning and PyTorch research with visa sponsorship.", 80.0, "[]", "LoRA experience matches.", "[]",
            "CRACKABLE_WITH_PREP", "APPLIED_SUCCESSFULLY", "ELIGIBLE", "OPEN", "APPLIED", "APPLIED_CONFIRMED",
            "onsite", "YES", "international", start_iso, start_iso, "Visa sponsored", "0-1 years", start_iso, exp_iso,
        ),
        (
            "leg-govt-1", "Project Associate AI", "IIT Hyderabad", "Hyderabad, India",
            "https://iith.ac.in/careers/ai-1", "Government-IIT",
            "Python ML project associate position.", 82.0, "[]", "Matches Python.", "[]",
            "CRACKABLE_WITH_PREP", "DISCOVERED", "ELIGIBLE", "OPEN", "NONE", "NOT_APPLIED",
            "onsite", "UNKNOWN", "india", start_iso, start_iso, "Eligible", "0-1 years", start_iso, exp_iso,
        ),
    ]
    conn.executemany(
        """
        INSERT INTO jobs_ledger (
            job_id, title, company, location, job_url, portal, description, selection_score,
            matching_projects, tailored_pitch, missing_skills, crackability, status, eligibility_status,
            availability_status, decision_status, application_status, remote_type, visa_sponsorship,
            track, posted_at, date_posted, eligibility_reason, experience_range_raw,
            availability_checked_at, availability_expires_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        rows,
    )
    conn.execute(
        """
        INSERT INTO walkin_drives (
            drive_id, company, role_title, experience_required, eligible_batches, drive_dates,
            reporting_time, venue_address, landmark, city, maps_url, skills_required, documents_required,
            salary_or_stipend, registration_url, source_platform, source_url, verified_status, notes,
            created_at, updated_at, starts_at, ends_at, event_timezone, checked_at, expires_at, evidence, eligibility_status
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            "drv-blr-real-1", "Aster AI Labs", "AI & Python Trainee Walk-In", "0-1 years", "2024",
            "Next Saturday", "10:00 AM", "HSR Layout Sector 2, Bengaluru", "Near BDA Complex", "Bengaluru",
            "https://maps.google.com/?q=Bengaluru", json.dumps(["Python", "FastAPI"]), json.dumps(["Resume PDF"]),
            "8 LPA", "https://aster.example/walkin", "Official Careers", "https://aster.example/walkin",
            "VERIFIED_ACTIVE", "Confirmed walk-in", start_iso, start_iso, start_iso, end_iso, "Asia/Kolkata",
            start_iso, exp_iso, json.dumps({"official_event": True, "quote": "AI Trainee Walk-in Bengaluru 0-1 yrs"}),
            "ELIGIBLE",
        ),
    )
    conn.execute(
        "INSERT INTO hr_outreach (job_id, company, recruiter_name, email, verification_status, email_subject, email_body, status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        ("leg-blr-1", "Aster Bengaluru", "Hiring Team", "careers@aster.example", "PUBLIC_SOURCE", "AI Application", "Hello", "DRAFT", start_iso),
    )
    conn.execute(
        "INSERT INTO application_sessions (session_id, job_id, status, event_log, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
        ("sess-1", "leg-blr-1", "STAGED", json.dumps([{"event": "STAGED"}]), start_iso, start_iso),
    )
    conn.commit()
    conn.close()


def test_original_profile_loads_resume_targets_and_matches_portfolio_projects():
    caps = load_env_safely()
    assert isinstance(caps, dict)
    assert caps["allow_auto_submit"] is False

    profile, meta = build_original_aaroh_profile(extract_pdf=True)
    assert len(profile.roles) >= 10
    assert "Python" in profile.skills
    assert len(profile.boards) >= 11
    assert "lever:gushwork" in profile.boards
    assert len(profile.portfolio_projects) >= 3
    assert len(profile.resume_text) > 100
    assert meta["target_companies_count"] >= 11

    posting = NormalizedPosting(
        job_id="proj-match-1",
        source_id="lever:gushwork",
        company_id="co-gush",
        company="Gushwork",
        title="Associate AI Engineer",
        location="Bengaluru, India",
        work_mode="hybrid",
        description="Looking for a Python engineer with LangGraph, FAISS retrieval, FastAPI, and Docker (0-1 years).",
        official_apply_url="https://jobs.lever.co/gushwork/999",
        source_url="https://jobs.lever.co/gushwork/999",
        posted_at=datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        posted_at_precision="exact",
        experience_min_years=0.0,
        experience_max_years=1.0,
    )
    bd = evaluate_posting(posting, profile)
    assert bd.eligibility.value == "eligible"
    assert any("Artha Lens" in p for p in bd.matching_projects)
    assert "Artha Lens" in bd.tailored_pitch

    # Whole-word boundary guard: "rag" must NOT match "average" or "storage"
    non_rag = posting.model_copy(update={"description": "Storage capacity average throughput 0-1 years SQL."})
    bd_non = evaluate_posting(non_rag, profile)
    assert not any("Samvaad" in p for p in bd_non.matching_projects)


def test_unified_legacy_api_sync_endpoints_and_demo_isolation(tmp_path, monkeypatch):
    monkeypatch.setenv("DRY_RUN", "true")
    monkeypatch.setenv("ALLOW_AUTO_SUBMIT", "false")
    legacy_db = tmp_path / "legacy_jobs.sqlite"
    _seed_temp_legacy_sqlite(legacy_db)

    app = create_app(db_path=tmp_path / "aaroh_v2.sqlite", demo=False, legacy_db_path=legacy_db)
    with TestClient(app, base_url="http://127.0.0.1:8090") as client:
        st = client.get("/api/state").json()
        assert st["legacy"]["available"] is True
        assert st["legacy"]["total_jobs"] == 4
        assert st["legacy"]["approved_count"] == 1
        assert st["legacy"]["applied_count"] == 1
        assert st["legacy"]["research_fellowship"] == 1
        assert st["legacy"]["govt_projects"] == 1
        assert st["legacy"]["walkin_count"] == 1
        assert st["legacy"]["hr_outreach_count"] == 1
        assert st["legacy"]["sessions_count"] == 1

        orig = client.get("/profiles/original").json()
        assert len(orig["portfolio_projects"]) >= 3
        assert len(orig["boards"]) >= 11
        assert orig["meta"]["resume_chars"] > 100

        sync = client.post("/profiles/original/sync", json={"limit": 50}).json()
        assert sync["counts"]["companies"] >= 11
        assert sync["counts"]["total"] == 4
        assert sync["counts"]["applied"] >= 1
        assert sync["counts"]["shortlisted"] >= 1

        jobs_resp = client.get("/jobs?q=LangGraph").json()
        assert jobs_resp["total"] >= 1
        assert any("Artha Lens" in p for p in jobs_resp["items"][0]["breakdown"]["matching_projects"])

        # Reject outside-db path traversal in migration preview
        assert client.post("/migrations/legacy-sqlite/preview", json={"path": "../outside.sqlite"}).status_code == 400
        assert client.post("/migrations/legacy-sqlite/preview", json={"path": str(legacy_db), "limit": -5}).status_code == 200

        for trk, expected_min in [
            ("all", 4), ("bengaluru", 1), ("remote_india", 1), ("international", 1),
            ("research", 1), ("govt_project", 1), ("shortlisted", 1), ("applied", 1),
        ]:
            resp = client.get(f"/api/legacy/opportunities?track={trk}").json()
            assert resp["available"] is True
            assert resp["total"] >= expected_min, f"Track {trk} returned {resp}"

        walkins = client.get("/api/legacy/walkins?city=Bengaluru").json()
        assert walkins["total"] == 1
        assert walkins["items"][0]["company"] == "Aster AI Labs"

        rem_track = client.get("/api/legacy/opportunities?track=remote_india").json()
        assert rem_track["total"] == 1
        assert rem_track["items"][0]["job_id"] == "leg-rem-1"

        intl_track = client.get("/api/legacy/opportunities?track=international").json()
        assert intl_track["total"] == 1
        assert intl_track["items"][0]["job_id"] == "leg-intl-1"

        orgs = client.get("/api/legacy/organizations?q=AVEVA").json()
        assert len(orgs["target_companies"]) >= 11
        assert orgs["items"][0]["email_provenance"] == "legacy_directory_template"

        hr = client.get("/api/legacy/hr-outreach").json()
        assert hr["total"] == 1
        assert hr["dry_run"] is True

        sess = client.get("/api/legacy/sessions").json()
        assert sess["total"] == 1
        assert sess["allow_auto_submit"] is False

        save_chat = client.post(
            "/api/research-chat/save",
            json={
                "title": "Chat Promoted AI Engineer",
                "company": "ChatCo",
                "url": "https://chatco.example/careers/ai-1",
                "location": "Bengaluru",
                "description": "Python FastAPI LangGraph",
                "origin": "Live site scan",
                "tracker_status": "shortlisted",
            },
        ).json()
        assert save_chat["saved"] is True
        assert save_chat["job"]["tracker_status"] == "shortlisted"

        tg = client.post("/api/alerts/telegram-digest").json()
        assert tg["status"] == "dry_run"

    # Demo mode must completely isolate legacy personal data
    demo_app = create_app(demo=True, legacy_db_path=legacy_db)
    with TestClient(demo_app, base_url="http://127.0.0.1:8090") as demo_client:
        d_state = demo_client.get("/api/state").json()
        assert d_state["demo"] is True
        assert d_state["legacy"]["available"] is False
        assert demo_client.post("/profiles/original/sync").status_code == 404
        assert demo_client.post("/migrations/legacy-sqlite/preview", json={"path": str(legacy_db)}).status_code == 404
        assert demo_client.post("/runs", json={"mode": "live", "cities": ["Bengaluru"]}).status_code == 400
        assert demo_client.get("/api/legacy/walkins").json()["items"] == []
        assert demo_client.get("/api/legacy/organizations").json()["items"] == []


def test_deep_jd_fresher_gate_and_similarity_search(tmp_path: Path):
    """Ensure senior JDs are caught via deep JD scan and fresher jobs rank by JD similarity across endpoints."""
    from fastapi.testclient import TestClient

    from aaroh.app import create_app

    legacy_db = tmp_path / "jobs_ledger_sim.sqlite"
    now_iso = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    conn = sqlite3.connect(legacy_db)
    conn.execute(
        """
        CREATE TABLE jobs_ledger (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            job_id TEXT UNIQUE,
            title TEXT,
            company TEXT,
            location TEXT,
            job_url TEXT,
            portal TEXT,
            description TEXT,
            selection_score REAL,
            matching_projects TEXT,
            tailored_pitch TEXT,
            missing_skills TEXT,
            crackability TEXT,
            status TEXT,
            eligibility_status TEXT,
            availability_status TEXT,
            decision_status TEXT,
            application_status TEXT,
            remote_type TEXT,
            visa_sponsorship TEXT,
            track TEXT,
            posted_at TEXT,
            date_posted TEXT,
            eligibility_reason TEXT,
            experience_range_raw TEXT,
            availability_checked_at TEXT,
            updated_at TEXT
        );
        """
    )
    rows = [
        (
            "leg-senior-hidden", "AI Engineer", "DeepCorp", "Bengaluru, India",
            "https://example.org/jobs/deep-senior", "Direct",
            "Founded 10 years ago. Requirements: Minimum 3+ years hands-on experience deploying enterprise LLMs and Kubernetes.",
            95.0, "[]", "Strong LLM keyword match.", "[]",
            "HIGH_BAR", "DISCOVERED", "NEEDS_REVIEW", "OPEN", "NONE", "NOT_APPLIED",
            "hybrid", "UNKNOWN", "india", now_iso, now_iso, "Check experience", "", now_iso, now_iso,
        ),
        (
            "leg-fresher-low", "Python Backend Developer", "CrudCo", "Bengaluru, India",
            "https://example.org/jobs/crud-py", "Direct",
            "0-1 years experience writing internal Flask CRUD tools and SQL reports.",
            85.0, "[]", "Matches Python.", "[]",
            "CRACKABLE_WITH_PREP", "DISCOVERED", "ELIGIBLE", "OPEN", "NONE", "NOT_APPLIED",
            "onsite", "UNKNOWN", "india", now_iso, now_iso, "Eligible 0-1 yr", "0-1 years", now_iso, now_iso,
        ),
        (
            "leg-fresher-high", "Associate GenAI Engineer", "Aster Bengaluru", "Bengaluru, India",
            "https://jobs.lever.co/gushwork/fresher-top", "Lever",
            "0-1 years experience building multi-agent retrieval pipelines with LangGraph, FAISS, Qdrant, FastAPI, and MCP.",
            88.0, json.dumps(["Artha Lens"]), "Direct Artha Lens match.", "[]",
            "PERFECTLY_CRACKABLE", "READY_TO_APPLY", "ELIGIBLE", "OPEN", "APPROVED", "NOT_APPLIED",
            "hybrid", "UNKNOWN", "india", now_iso, now_iso, "Eligible 0-1 yr", "0-1 years", now_iso, now_iso,
        ),
    ]
    conn.executemany(
        """
        INSERT INTO jobs_ledger (
            job_id, title, company, location, job_url, portal, description, selection_score,
            matching_projects, tailored_pitch, missing_skills, crackability, status, eligibility_status,
            availability_status, decision_status, application_status, remote_type, visa_sponsorship,
            track, posted_at, date_posted, eligibility_reason, experience_range_raw,
            availability_checked_at, updated_at
        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """,
        rows,
    )
    conn.commit()
    conn.close()

    app = create_app(demo=False, legacy_db_path=legacy_db)
    with TestClient(app, base_url="http://127.0.0.1:8090") as client:
        sync = client.post("/profiles/original/sync").json()
        assert sync["synced_jobs"] == 3

        # v2 Shortlist with fresher_only=true excludes leg-senior-hidden and ranks leg-fresher-high first
        v2_res = client.get("/jobs?fresher_only=true&sort=similarity").json()
        v2_ids = [item["job_id"] for item in v2_res["items"]]
        assert "leg-senior-hidden" not in v2_ids
        assert v2_ids[0] == "leg-fresher-high"
        assert v2_res["items"][0]["breakdown"]["fresher_fit"] == "fresher_match"

        # Multi-word conceptual query in /jobs finds retrieval/multi-agent job without exact full-phrase match
        v2_q = client.get("/jobs?q=retrieval+vector+multi+agent&fresher_only=true&sort=similarity").json()
        assert any(item["job_id"] == "leg-fresher-high" for item in v2_q["items"])

        # Legacy Opportunities endpoint excludes 3+ YOE job via full-JD scan & sorts by JD similarity
        leg_res = client.get("/api/legacy/opportunities?track=all&fresher_only=true&sort=similarity").json()
        leg_ids = [item["job_id"] for item in leg_res["items"]]
        assert "leg-senior-hidden" not in leg_ids
        assert leg_ids[0] == "leg-fresher-high"
        assert leg_res["items"][0]["similarity_score"] > 0
        assert len(leg_res["items"][0]["jd_highlights"]) >= 1

        # Multi-word conceptual query on Legacy Opportunities
        leg_q = client.get("/api/legacy/opportunities?q=retrieval+vector+langgraph&fresher_only=true").json()
        assert leg_q["total"] >= 1
        assert leg_q["items"][0]["job_id"] == "leg-fresher-high"

        # Research Chat respects fresher cap over full JDs & includes similarity/highlights
        chat = client.post(
            "/api/research-chat",
            json={"message": "Find GenAI LangGraph RAG roles in Bengaluru"},
        ).json()
        chat_ids = [card["job_id"] for card in chat["jobs"]]
        assert "leg-senior-hidden" not in chat_ids
        assert chat_ids[0] == "leg-fresher-high"
        assert chat["jobs"][0]["similarity"] is not None


def test_deep_jd_fresher_gate_and_similarity_search(tmp_path, monkeypatch):
    legacy_db = tmp_path / "deep_jd_legacy.sqlite"
    conn = sqlite3.connect(legacy_db)
    now = datetime.now(timezone.utc)
    start_iso = now.replace(microsecond=0).isoformat().replace("+00:00", "Z")
    exp_iso = (now + timedelta(days=5)).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    conn.executescript(
        """
        CREATE TABLE jobs_ledger (
            id INTEGER PRIMARY KEY, job_id TEXT UNIQUE, title TEXT, company TEXT, location TEXT,
            job_url TEXT, portal TEXT, description TEXT, selection_score REAL,
            matching_projects TEXT, tailored_pitch TEXT, missing_skills TEXT,
            crackability TEXT, status TEXT, eligibility_status TEXT, availability_status TEXT,
            decision_status TEXT, application_status TEXT, remote_type TEXT, visa_sponsorship TEXT,
            track TEXT, posted_at TEXT, date_posted TEXT, eligibility_reason TEXT,
            experience_range_raw TEXT, availability_checked_at TEXT, availability_expires_at TEXT,
            updated_at TEXT
        );
        """
    )
    conn.executemany(
        """
        INSERT INTO jobs_ledger (
            job_id, title, company, location, job_url, portal, description, selection_score,
            matching_projects, tailored_pitch, missing_skills, crackability, status, eligibility_status,
            availability_status, decision_status, application_status, remote_type, visa_sponsorship,
            track, posted_at, date_posted, eligibility_reason, experience_range_raw,
            availability_checked_at, availability_expires_at, updated_at
        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """,
        [
            (
                "leg-hidden-exp", "AI Engineer", "SeniorHiddenCo", "Bengaluru, India",
                "https://example.org/jobs/hidden-exp", "Lever",
                "Founded 10 years ago. Requirements: Minimum 3+ years production experience building LangGraph agents.",
                95.0, "[]", "High stack match", "[]", "NEEDS_WORK", "DISCOVERED", "NEEDS_REVIEW", "OPEN",
                "NONE", "NOT_APPLIED", "hybrid", "UNKNOWN", "india", start_iso, start_iso, "", "", start_iso, exp_iso, start_iso,
            ),
            (
                "leg-fresher-low", "Python Backend Engineer", "CrudCo", "Bengaluru, India",
                "https://example.org/jobs/crud", "Greenhouse",
                "0-1 years experience writing internal Flask CRUD tools and SQL reports.",
                86.0, "[]", "Basic Python match", "[]", "CRACKABLE", "READY_TO_APPLY", "ELIGIBLE", "OPEN",
                "NONE", "NOT_APPLIED", "onsite", "UNKNOWN", "india", start_iso, start_iso, "Eligible", "0-1 years", start_iso, exp_iso, start_iso,
            ),
            (
                "leg-fresher-high", "Associate GenAI Engineer", "Aster Bengaluru", "Bengaluru, India",
                "https://jobs.lever.co/gushwork/777", "Lever",
                "0-1 years experience building multi-agent retrieval pipelines with LangGraph, FAISS, Qdrant, FastAPI, and MCP.",
                89.0, json.dumps(["Artha Lens"]), "Direct project fit.", "[]", "PERFECTLY_CRACKABLE", "READY_TO_APPLY", "ELIGIBLE", "OPEN",
                "APPROVED", "NOT_APPLIED", "hybrid", "UNKNOWN", "india", start_iso, start_iso, "Eligible 0-1 yr", "0-1 years", start_iso, exp_iso, start_iso,
            ),
        ],
    )
    conn.commit()
    conn.close()

    from aaroh.models import ProfileInput

    prof = ProfileInput(
        resume_text="Built multi-agent LangGraph retrieval pipelines using FAISS, Qdrant, FastAPI, MCP, and Python.",
        roles=["AI Engineer", "Associate GenAI Engineer"],
        skills=["Python", "FastAPI", "LangGraph", "RAG", "FAISS", "Qdrant", "MCP"],
        locations=["Bengaluru"],
        workplace="any",
        max_experience_years=1.0,
        portfolio_projects=[{
            "name": "Artha Lens",
            "tech_stack": "LangGraph FAISS Qdrant FastAPI Python",
            "impact_summary": "Hybrid financial RAG and citation engine.",
        }],
    )
    monkeypatch.setenv("DRY_RUN", "true")
    monkeypatch.setenv("ALLOW_AUTO_SUBMIT", "false")
    monkeypatch.setattr("aaroh.legacy_bridge.build_original_aaroh_profile", lambda extract_pdf=True: (prof, {"has_resume": True, "resume_filename": "mock.pdf", "target_companies_count": 0}))

    app = create_app(demo=False, legacy_db_path=legacy_db)
    with TestClient(app, base_url="http://127.0.0.1:8090") as client:
        assert client.post("/profiles/original/sync").status_code == 200

        v2 = client.get("/jobs?fresher_only=true&sort=similarity").json()
        v2_ids = [item["job_id"] for item in v2["items"]]
        assert "leg-hidden-exp" not in v2_ids
        assert v2_ids[0] == "leg-fresher-high"
        assert v2["items"][0]["breakdown"]["similarity_score"] > v2["items"][1]["breakdown"]["similarity_score"]

        v2_sem = client.get("/jobs?q=retrieval vector multi agent&fresher_only=true&sort=similarity").json()
        assert any(item["job_id"] == "leg-fresher-high" for item in v2_sem["items"])

        leg = client.get("/api/legacy/opportunities?track=all&fresher_only=true&sort=similarity").json()
        leg_ids = [item["job_id"] for item in leg["items"]]
        assert "leg-hidden-exp" not in leg_ids
        assert leg_ids[0] == "leg-fresher-high"
        assert leg["items"][0]["similarity_score"] > leg["items"][1]["similarity_score"]
        assert len(leg["items"][0]["jd_highlights"]) >= 1

        leg_q = client.get("/api/legacy/opportunities?q=retrieval vector langgraph&fresher_only=true").json()
        assert leg_q["items"][0]["job_id"] == "leg-fresher-high"

        chat = client.post("/api/research-chat", json={"message": "Find GenAI LangGraph RAG roles in Bengaluru"}).json()
        chat_ids = [card["job_id"] for card in chat["jobs"]]
        assert "leg-hidden-exp" not in chat_ids
        assert chat_ids[0] == "leg-fresher-high"
        assert chat["jobs"][0]["similarity"] is not None
