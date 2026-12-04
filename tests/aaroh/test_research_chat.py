import asyncio
import sqlite3
from contextlib import closing

import httpx
from fastapi.testclient import TestClient

from aaroh.app import create_app
from aaroh.career_crawl import crawl_html, public_site


def test_chat_searches_legacy_records_and_preserves_application_status(tmp_path, monkeypatch):
    legacy_path = tmp_path / "legacy.sqlite"
    with closing(sqlite3.connect(legacy_path)) as conn:
        conn.execute("""CREATE TABLE jobs_ledger(
            job_id, title, company, job_url, location, application_status, description
        )""")
        conn.executemany("INSERT INTO jobs_ledger VALUES(?,?,?,?,?,?,?)", [
            ("one", "GenAI Engineer", "Example Research", "https://jobs.example/one", "Bangalore", "",
             "Build retrieval systems with Python."),
            ("two", "GenAI Engineer", "Example Systems", "https://jobs.example/two", "Hyderabad", "",
             "Build language models with Python."),
            ("three", "Data Scientist", "Example Data", "https://jobs.example/three", "Hyderabad", "APPLIED_CONFIRMED",
             "Build data pipelines and train models."),
        ])
        conn.commit()
    original = legacy_path.read_bytes()

    app = create_app(db_path=":memory:", legacy_db_path=legacy_path)
    with TestClient(app) as client:
        first = client.post("/api/research-chat", json={"message": "Find GenAI roles in Bengaluru"}).json()
        assert [job["job_id"] for job in first["jobs"]] == ["one"]
        second = client.post("/api/research-chat", json={
            "message": "What about Hyderabad?", "previous_query": first["query"],
        }).json()
        assert [job["job_id"] for job in second["jobs"]] == ["two"]
        applied = client.post("/api/research-chat", json={"message": "Show my applied jobs"}).json()["jobs"]
        assert [job["tracker"] for job in applied] == ["applied"]
        assert applied[0]["apply_url"] == ""
        assert legacy_path.read_bytes() == original

        sources = client.get("/api/research-chat/sources", params={"q": "T-Hub"}).json()
        assert sources["sources"][0]["origin"] == "Antigravity handoff"
        response = client.post("/api/research-chat", json={
            "message": "Show jobs", "mode": "scan", "sites": ["http://127.0.0.1/"],
        })
        assert response.status_code == 422
        portal_scan = client.post("/api/research-chat", json={"message": "Scan linkedin.com for AI roles."}).json()
        assert portal_scan["reports"][0]["url"] == "https://linkedin.com/"
        assert "Add Portal Link" in portal_scan["reports"][0]["issues"][0]
        monkeypatch.setenv("AAROH_ACCESS_TOKEN", "research-token")
        assert client.get("/api/research-chat/sources").status_code == 401


def test_scan_follows_career_links_and_reports_unverified_jsonld(monkeypatch):
    async def resolve(url):
        return ["8.8.8.8"]

    monkeypatch.setattr("aaroh.career_crawl.resolve_public_addresses", resolve)
    fetched = []
    pages = {
        ("example.com", "/robots.txt"): (200, "User-agent: *\nDisallow: /jobs/private*"),
        ("example.com", "/"): (200, '<a href="/jobs">Jobs</a>'),
        ("example.com", "/jobs"): (200, '''<link rel="next" href="/jobs?page=2">
          <a href="/jobs/private-1">Private jobs</a><a href="https://outside.example/jobs">Other jobs</a>'''),
        ("example.com", "/jobs?page=2"): (200, '''<title>Current roles</title>
          <script type="application/ld+json">
          {"@type":"JobPosting","title":"ML Engineer","hiringOrganization":"Example",
           "description":"Build production machine learning systems.","url":"https://example.com/jobs/ml"}
          </script>'''),
    }

    def serve(request):
        assert request.url.host == "8.8.8.8"
        assert request.extensions["sni_hostname"] == "example.com"
        key = (request.headers["host"], request.url.raw_path.decode())
        fetched.append(key)
        status, body = pages[key]
        return httpx.Response(status, text=body, headers={"content-type": "text/plain" if key[1] == "/robots.txt" else "text/html"})

    async def run():
        result = {"url": public_site("example.com"), "pages": [], "postings": [], "boards": [], "issues": []}
        async with httpx.AsyncClient(transport=httpx.MockTransport(serve)) as client:
            await crawl_html(client, result, name="Example", fixture=False)
        return result

    result = asyncio.run(run())
    assert fetched == list(pages)
    assert [page["title"] for page in result["pages"]][-1] == "Current roles"
    assert result["postings"][0]["listing_verification"] == "unverified_lead"
    assert result["postings"][0]["official_apply_url"] == ""
    assert any("robots.txt" in issue for issue in result["issues"])
