"""End-to-end FastAPI HTTP, SSE, auth/Origin, portal import, export, and /mcp tests."""
from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from aaroh.app import create_app

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def test_fastapi_workspace_full_flow_and_security(tmp_path, monkeypatch):
    app = create_app(db_path=tmp_path / "api_test.sqlite", demo=False)
    with TestClient(app, base_url="http://127.0.0.1:8090") as client:
        # 1. Security headers + Origin check
        home = client.get("/")
        assert home.status_code == 200
        assert "default-src 'self'" in home.headers["content-security-policy"]

        bad_origin = client.post("/profiles/demo", headers={"Origin": "https://evil.example"})
        assert bad_origin.status_code == 403

        # 2. Resume upload (.docx)
        docx_bytes = (FIXTURES / "sample-resume.docx").read_bytes()
        up = client.post(
            "/profiles/resume",
            files={"file": ("sample-resume.docx", docx_bytes, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
        )
        assert up.status_code == 200
        assert "Python" in up.json()["extracted_skills"]

        # 3. Save profile & run fixture workflow synchronously
        prof_res = client.post("/profiles/demo")
        assert prof_res.status_code == 200

        run_res = client.post("/runs?sync=true", json={"mode": "fixture", "cities": ["Bengaluru"]})
        assert run_res.status_code == 200
        run_id = run_res.json()["run_id"]
        assert run_res.json()["status"] == "completed"

        # 4. Stream SSE events for completed run
        sse = client.get(f"/runs/{run_id}/events")
        assert sse.status_code == 200
        assert "stage_completed" in sse.text

        # 5. List jobs, inspect evidence, update tracker status
        jobs = client.get("/jobs?eligibility=eligible").json()["items"]
        assert len(jobs) >= 1
        jid = jobs[0]["job_id"]
        ev = client.get(f"/jobs/{jid}/evidence").json()
        assert ev["official_apply_url"].startswith("https://")

        patched = client.patch(f"/jobs/{jid}/status", json={"status": "applied", "note": "Applied via employer URL"})
        assert patched.status_code == 200
        assert patched.json()["updated"]["status"] == "applied"

        # 6. Portal import atomic batch validation
        bad_import = client.post("/jobs/import", json={"jobs": [
            {"url": "https://www.naukri.com/job-1", "title": "Good"},
            {"url": "javascript:alert(1)", "title": "Bad"},
        ]})
        assert bad_import.status_code == 400

        good_import = client.post("/jobs/import", json={"jobs": [
            {"url": "https://www.naukri.com/job-ai-99?utm_source=alert", "title": "AI Engineer", "company": "PortCo", "location": "Bengaluru"},
        ]})
        assert good_import.status_code == 200

        # 7. Excel and CSV exports
        xlsx = client.get("/exports/shortlist.xlsx")
        assert xlsx.status_code == 200
        assert xlsx.content[:2] == b"PK"

        csv_resp = client.get("/exports/shortlist.csv")
        assert csv_resp.status_code == 200
        assert "official_apply_url" in csv_resp.text

        # 8. Streamable HTTP MCP endpoint (/mcp)
        mcp_headers = {"Accept": "application/json, text/event-stream"}
        init_mcp = client.post("/mcp/", headers=mcp_headers, json={
            "jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "pytest", "version": "1"}},
        })
        assert init_mcp.status_code == 200
        assert init_mcp.json()["result"]["serverInfo"]["name"] == "aaroh-shortlist"

        list_mcp = client.post("/mcp/", headers=mcp_headers, json={
            "jsonrpc": "2.0", "id": 2, "method": "tools/call",
            "params": {"name": "list_verified_matches", "arguments": {"status": "applied"}},
        })
        assert list_mcp.status_code == 200
        assert list_mcp.json()["result"]["structuredContent"]["matches"][0]["tracker_status"] == "applied"

        # 9. Optional Bearer auth enforcement
        monkeypatch.setenv("AAROH_ACCESS_TOKEN", "secret-token-xyz")
        assert client.get("/api/state").status_code == 401
        assert client.get("/api/state", headers={"Authorization": "Bearer secret-token-xyz"}).status_code == 200


def test_demo_mode_populates_synthetic_workspace():
    app = create_app(demo=True)
    with TestClient(app, base_url="http://127.0.0.1:8090") as client:
        snap = client.get("/api/state").json()
        assert snap["demo"] is True
        assert snap["counts"]["eligible"] >= 1
        assert snap["latest_run"]["status"] == "completed"
