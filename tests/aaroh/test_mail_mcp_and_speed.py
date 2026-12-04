"""Tests for response speed, caching/GZip, MCP crawling, 6h Tavily walk-in scout, and Mail MCP digest."""
from __future__ import annotations

import asyncio
import json
import sqlite3
import time
from pathlib import Path

from fastapi.testclient import TestClient

from aaroh.app import create_app
from aaroh.mail_mcp import create_mail_mcp_server
from aaroh.models import ApplyUrlVerificationStatus, EvidenceQuote, ListingVerificationStatus, NormalizedPosting, ProfileInput
from aaroh.storage import AarohLedger


def _seed_large_jobs(ledger: AarohLedger, count: int = 80) -> list[str]:
    long_desc = ("Python LangGraph RAG FastAPI FAISS Docker MCP AI Engineer 0-1 years. " * 115).strip()
    assert len(long_desc) > 7000
    postings: list[NormalizedPosting] = []
    for i in range(count):
        is_senior = i >= count - 5
        title = f"Senior Staff Java Architect {i}" if is_senior else f"Associate GenAI Engineer {i}"
        desc = ("Java Spring Boot 8+ years experience required. " * 100) if is_senior else long_desc
        postings.append(
            NormalizedPosting(
                job_id=f"speed:job-{i}",
                source_id="ats:lever:aster",
                company_id=f"co-speed-{i % 10}",
                company=f"Aster Labs {i % 10}",
                company_domain="aster.example",
                title=title,
                location="Bengaluru, India",
                work_mode="hybrid",
                experience_min_years=8.0 if is_senior else 0.0,
                experience_max_years=12.0 if is_senior else 1.0,
                experience_raw="8+ years" if is_senior else "0-1 years",
                description=desc,
                official_apply_url=f"https://jobs.lever.co/aster/job-{i}",
                source_url=f"https://jobs.lever.co/aster/job-{i}",
                listing_verification=ListingVerificationStatus.VERIFIED_OPEN,
                apply_url_verification=ApplyUrlVerificationStatus.VERIFIED_OFFICIAL,
                quotes=[
                    EvidenceQuote(
                        field="experience",
                        statement="0-1 years experience",
                        source_url=f"https://jobs.lever.co/aster/job-{i}",
                        source_type="ats",
                        observed_at="2026-12-01T00:00:00Z",
                    )
                ],
            )
        )
    ledger.upsert_jobs_direct(postings)
    return [p.job_id for p in postings]


def test_speed_caching_gzip_trimming_and_invalidation(tmp_path):
    app = create_app(db_path=tmp_path / "speed.sqlite", demo=False, legacy_db_path=tmp_path / "missing_legacy.sqlite")
    ledger: AarohLedger = app.state.ledger
    job_ids = _seed_large_jobs(ledger, count=60)

    with TestClient(app, base_url="http://127.0.0.1:8090") as client:
        prof = {
            "roles": ["Associate GenAI Engineer", "AI Engineer"],
            "skills": ["Python", "LangGraph", "RAG", "FastAPI", "FAISS", "MCP"],
            "locations": ["Bengaluru"],
            "max_experience_years": 1.0,
            "resume_text": "B.Tech AI 2024 fresher. Built LangGraph RAG FastAPI FAISS MCP systems.",
        }
        save_res = client.post("/api/profile", json=prof)
        assert save_res.status_code == 200

        # Warm & cold local timing < 300ms + gzip + trimmed descriptions on list views
        for path in ("/api/state", "/api/public/feed", "/jobs?limit=50"):
            t0 = time.perf_counter()
            r1 = client.get(path, headers={"Accept-Encoding": "gzip"})
            t1 = (time.perf_counter() - t0) * 1000
            t2_start = time.perf_counter()
            r2 = client.get(path, headers={"Accept-Encoding": "gzip"})
            t2 = (time.perf_counter() - t2_start) * 1000
            assert r1.status_code == 200
            assert r2.status_code == 200
            assert t1 < 300.0, f"{path} cold took {t1:.1f}ms"
            assert t2 < 300.0, f"{path} warm took {t2:.1f}ms"
            assert r2.headers.get("content-encoding") == "gzip"

        jobs_data = client.get("/jobs?limit=50").json()
        assert jobs_data["total"] == 60
        assert len(jobs_data["items"][0]["description"]) <= 400
        assert jobs_data["items"][0]["quotes"] == []

        # Full description & quotes remain intact in /jobs/{id}/evidence
        ev = client.get(f"/jobs/{job_ids[0]}/evidence").json()
        assert len(ev["description"]) > 7000
        assert len(ev["quotes"]) == 1

        # Explicit cache invalidation on tracker status update
        before_short = client.get("/api/state").json()["counts"]["shortlisted"]
        patch_res = client.patch(f"/jobs/{job_ids[0]}/status", json={"status": "shortlisted", "note": "Great fit"})
        assert patch_res.status_code == 200
        after_short = client.get("/api/state").json()["counts"]["shortlisted"]
        assert after_short == before_short + 1


def test_mcp_crawling_and_6h_tavily_walkin_scout(tmp_path, monkeypatch):
    from aaroh import multi_source_crawler as msc

    legacy_db = tmp_path / "jobs_ledger.sqlite"
    sqlite3.connect(legacy_db).close()

    # Verify target_companies.json dict parsing no longer raises AttributeError
    board_keys = msc._load_target_board_keys()
    assert "lever:gushwork" in board_keys

    # Mock TavilyClient.search to simulate a live Tavily walk-in discovery + AI job hit
    async def _fake_tavily_search(self, queries, *, mode, run_id, max_results=8):
        if "walkin" in run_id:
            return {
                "ok": True,
                "mode": "live",
                "results": [
                    {
                        "title": "Walk-In Drive: Associate AI Engineer at Aster Labs Bengaluru",
                        "url": "https://aster.example/walkin-drive-ai",
                        "content": (
                            "Walk-In Drive for Associate AI Engineer Python LangGraph RAG\n"
                            "Company: Aster Labs\n"
                            "Role: Associate AI Engineer\n"
                            "Drive Date: 2026-12-12\n"
                            "Reporting Time: 10:00 AM\n"
                            "Venue: HSR Layout Sector 2, Bengaluru\n"
                            "City: Bengaluru\n"
                            "Experience: 0-1 years\n"
                        ),
                    }
                ],
                "traces": [{"tool_name": "tavily_search", "duration_ms": 12}],
            }
        return {
            "ok": True,
            "mode": "live",
            "results": [
                {
                    "title": "GenAI Engineer Fresher - Aster AI",
                    "url": "https://jobs.lever.co/aster/genai-tavily-1",
                    "content": "Python LangGraph RAG FastAPI 0-1 years Bengaluru.",
                }
            ],
            "traces": [{"tool_name": "tavily_search", "duration_ms": 15}],
        }

    monkeypatch.setattr("aaroh.mcp_clients.tavily_client.TavilyClient.search", _fake_tavily_search)

    app = create_app(db_path=tmp_path / "walkin_test.sqlite", demo=False, legacy_db_path=legacy_db)
    with TestClient(app, base_url="http://127.0.0.1:8090") as client:
        st = client.get("/api/autorun/status").json()
        assert st["walkin_interval_minutes"] == 360

        cfg = client.post("/api/autorun/configure", json={"walkin_interval_minutes": 360}).json()
        assert cfg["walkin_interval_minutes"] == 360

        w_res = client.post("/api/walkins/autorun-now")
        assert w_res.status_code == 200
        w_body = w_res.json()
        assert w_body["status"] == "completed"
        assert w_body["walkins_found"] >= 1
        assert w_body["upserted"] >= 1
        assert w_body["autorun"]["walkin_last_run_at"] is not None
        assert w_body["autorun"]["walkin_next_run_at"] is not None

        walkins_list = client.get("/api/legacy/walkins").json()
        assert walkins_list["total"] >= 1
        assert any("Aster Labs" in item["company"] for item in walkins_list["items"])

        telemetry = client.get("/telemetry").json()["events"]
        assert any(e["category"] == "walkin_scout" for e in telemetry)

    # Verify crawler MCP ATS + Tavily path directly
    async def _fake_ats_mcp(board_keys, *, fixture=False):
        return [
            (
                "lever:gushwork",
                {
                    "ok": True,
                    "postings": [
                        {
                            "company": "Gushwork",
                            "title": "Associate AI Engineer",
                            "location": "Bengaluru",
                            "official_apply_url": "https://jobs.lever.co/gushwork/ai-99",
                            "description": "Python LangGraph RAG 0-1 years",
                        }
                    ],
                },
            )
        ]

    async def _empty_feeds():
        return []

    monkeypatch.setattr(msc, "_fetch_ats_boards_via_mcp", _fake_ats_mcp)
    monkeypatch.setattr(msc, "_fetch_public_feeds", _empty_feeds)
    monkeypatch.setattr(msc, "ORG_ROSTER_PATH", tmp_path / "no_roster.csv")
    monkeypatch.setattr(msc, "crawl_site", lambda url: asyncio.sleep(0, result={"postings": []}))

    c_ledger = AarohLedger(":memory:")
    c_prof = ProfileInput(roles=["Associate AI Engineer"], skills=["Python", "LangGraph", "RAG"], locations=["Bengaluru"])
    c_ledger.save_profile(c_prof)
    c_res = asyncio.run(msc.crawl_all_sources(c_ledger, c_prof, cities=["Bengaluru"], mode="live"))
    assert c_res["crawled_total"] >= 2
    assert "list_public_postings" in c_res["mcp_tools_used"]
    assert "tavily_search" in c_res["mcp_tools_used"]
    c_ledger.close()


def test_mail_mcp_tools_config_preview_and_smtp_delivery(tmp_path, monkeypatch):
    app = create_app(db_path=tmp_path / "mail.sqlite", demo=False, legacy_db_path=tmp_path / "missing.sqlite")
    ledger: AarohLedger = app.state.ledger
    _seed_large_jobs(ledger, count=12)
    ledger.save_profile(ProfileInput(roles=["Associate GenAI Engineer"], skills=["Python", "LangGraph", "RAG"], locations=["Bengaluru"]))
    from aaroh.legacy_bridge import recompute_all_matches
    recompute_all_matches(ledger, ProfileInput(**ledger.get_profile()["profile"]), ledger.get_profile()["profile_version"])

    # Standalone Mail MCP server exposes both tools
    mail_srv = create_mail_mcp_server(ledger, tmp_path / "missing.sqlite")
    tools = asyncio.run(mail_srv.list_tools())
    assert {t.name for t in tools} >= {"preview_resume_mail_digest", "send_resume_mail_digest"}

    monkeypatch.setenv("DRY_RUN", "true")
    monkeypatch.delenv("GMAIL_SMTP_USER", raising=False)
    monkeypatch.delenv("GMAIL_SMTP_APP_PASSWORD", raising=False)

    with TestClient(app, base_url="http://127.0.0.1:8090") as client:
        # Default cadence is every 6 hours (360m)
        init_cfg = client.get("/api/mail-digest/config").json()
        assert init_cfg["interval_minutes"] == 360

        # Invalid email rejected
        bad = client.post("/api/mail-digest/config", json={"recipient_email": "not-an-email"})
        assert bad.status_code == 400

        # Valid multipart résumé attachment on /api/mail-digest/config persists resume without exposing raw text
        mp_cfg = client.post(
            "/api/mail-digest/config",
            files={"file": ("cv_3h.txt", b"Python LangGraph RAG FastAPI FAISS MCP fresher 2025", "text/plain")},
            data={"recipient_email": "candidate@example.com", "enabled": "true", "interval_minutes": "180", "fresher_only": "true"},
        )
        assert mp_cfg.status_code == 200
        mp_data = mp_cfg.json()
        assert mp_data["enabled"] is True
        assert mp_data["interval_minutes"] == 180
        assert mp_data["has_resume"] is True
        assert mp_data["resume_filename"] == "cv_3h.txt"
        assert "resume_text" not in mp_data

        # Valid config persisted without exposing raw resume_text
        cfg = client.post(
            "/api/mail-digest/config",
            json={
                "recipient_email": "candidate@example.com",
                "enabled": True,
                "interval_minutes": 180,
                "fresher_only": True,
                "skills": ["Python", "LangGraph", "RAG"],
                "resume_text": "Built LangGraph RAG FastAPI MCP systems.",
                "resume_filename": "resume.txt",
            },
        )
        assert cfg.status_code == 200
        cdata = cfg.json()
        assert cdata["enabled"] is True
        assert cdata["interval_minutes"] == 180
        assert cdata["has_resume"] is True
        assert "resume_text" not in cdata
        assert cdata["dry_run"] is True
        assert cdata["smtp_configured"] is False

        # Honest dry-run response when DRY_RUN=true + high-similarity AI matches prioritized
        dry = client.post("/api/mail-digest/send-now", json={"fresher_only": True, "max_jobs": 5})
        assert dry.status_code == 200
        dbody = dry.json()
        assert dbody["status"] == "dry_run"
        assert dbody["dry_run"] is True
        assert dbody["jobs_included"] == 5
        assert dbody["top_jobs"][0]["similarity_score"] >= 55.0
        assert all("Senior Staff Java" not in j["title"] for j in dbody["top_jobs"])
        assert "Aaroh Resume-Matched Job Digest" in dbody["preview_html"]

        # Multipart résumé upload + preview_only
        mp = client.post(
            "/api/mail-digest/send-now",
            files={"file": ("my_cv.txt", b"Python LangGraph RAG FAISS FastAPI fresher 2025", "text/plain")},
            data={"recipient_email": "candidate@example.com", "preview_only": "true", "fresher_only": "true"},
        )
        assert mp.status_code == 200
        assert mp.json()["status"] == "preview"
        assert mp.json()["jobs_included"] >= 1

        # /mcp Streamable HTTP endpoint also exposes Mail MCP tools
        mcp_hdrs = {"Accept": "application/json, text/event-stream"}
        mcp_call = client.post(
            "/mcp/",
            headers=mcp_hdrs,
            json={
                "jsonrpc": "2.0",
                "id": 9,
                "method": "tools/call",
                "params": {"name": "preview_resume_mail_digest", "arguments": {"max_jobs": 3}},
            },
        )
        assert mcp_call.status_code == 200
        assert mcp_call.json()["result"]["structuredContent"]["status"] == "preview"

        # Live SMTP send when DRY_RUN=false and credentials configured
        sent_calls: list[tuple[str, str]] = []

        class _FakeSMTP:
            def __init__(self, host, port, timeout=15):
                self.host = host
                self.port = port

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def login(self, user, pwd):
                sent_calls.append(("login", user))

            def sendmail(self, sender, recipient, raw_bytes):
                sent_calls.append(("send", recipient))

        monkeypatch.setenv("DRY_RUN", "false")
        monkeypatch.setenv("GMAIL_SMTP_USER", "sender@example.com")
        monkeypatch.setenv("GMAIL_SMTP_APP_PASSWORD", "app-pass-xyz")
        monkeypatch.setattr("aaroh.mail_mcp.smtplib.SMTP_SSL", _FakeSMTP)

        live = client.post("/api/mail-digest/send-now", json={"recipient_email": "candidate@example.com"})
        assert live.status_code == 200
        lbody = live.json()
        assert lbody["status"] == "sent"
        assert lbody["dry_run"] is False
        assert lbody["smtp_configured"] is True
        assert ("send", "candidate@example.com") in sent_calls
