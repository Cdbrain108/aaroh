import asyncio
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from modules.vacancy_contract import content_digest
from tests.factories import verified_job

LONG_FRESHER_AI_JD = (
    "We are hiring an entry-level / fresher Generative AI & LLM Engineer (0-1 years experience) "
    "in Bengaluru, India. Requirements: strong Python programming, PyTorch, HuggingFace Transformers, "
    "LLM fine-tuning, Retrieval-Augmented Generation (RAG), LangChain, FastAPI microservice deployment, "
    "SQLite/PostgreSQL vector databases, Docker, Git, and REST API testing. Recent B.Tech / B.E. 2024 graduates welcome."
)


def _setup_isolated_db(tmp_path, monkeypatch):
    import db.database as database
    import modules.dashboard_api as dashboard_api
    import modules.walkin_scout as walkin_scout
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    db_file = tmp_path / "test_ledger.sqlite"
    engine = create_engine(
        f"sqlite:///{db_file}",
        connect_args={"check_same_thread": False},
        future=True,
    )
    monkeypatch.setattr(database, "DB_PATH", db_file)
    monkeypatch.setattr(database, "engine", engine)
    monkeypatch.setattr(
        database,
        "SessionLocal",
        sessionmaker(autocommit=False, autoflush=False, bind=engine),
    )
    monkeypatch.setattr(walkin_scout, "DB_PATH", db_file)
    database.init_db()
    walkin_scout.init_walkin_table(db_file)
    monkeypatch.setenv("AUTOAPPLY_ACCESS_TOKEN", "")
    store = dashboard_api.DashboardStore(db_file, ROOT / "config" / "candidate_profile.json")
    return database, dashboard_api, store, db_file, engine


def _orm_job(database, **overrides):
    ev_override = overrides.pop("evidence", None)
    data = verified_job(**overrides)
    if ev_override is not None:
        base_ev = data.get("evidence") if isinstance(data.get("evidence"), dict) else {}
        extra_ev = json.loads(ev_override) if isinstance(ev_override, str) else dict(ev_override)
        merged = {**base_ev, **extra_ev}
        if isinstance(base_ev.get("verification"), dict) and isinstance(extra_ev.get("verification"), dict):
            merged["verification"] = {**base_ev["verification"], **extra_ev["verification"]}
        data["evidence"] = merged
    ev = data.get("evidence") if isinstance(data.get("evidence"), dict) else {}
    if isinstance(ev.get("employer"), dict):
        emp = dict(ev["employer"])
        emp["name"] = data.get("company")
        ev["employer"] = emp
    if isinstance(ev.get("verification"), dict):
        ver = dict(ev["verification"])
        ver.setdefault("checked_url", data.get("job_url"))
        ver["company"] = data.get("company")
        ver["title"] = data.get("title")
        if "content_hash" not in (ev_override.get("verification", {}) if isinstance(ev_override, dict) else {}):
            ver["content_hash"] = content_digest(data.get("description"))
        ev["verification"] = ver
        data["evidence"] = ev
    cols = {c.name for c in database.JobPosting.__table__.columns}
    filtered = {
        k: (json.dumps(v) if isinstance(v, (dict, list)) else v)
        for k, v in data.items()
        if k in cols
    }
    return database.JobPosting(**filtered)


def test_db_version_invalidation_and_absent_assessment_fingerprints(tmp_path, monkeypatch):
    database, _, store, _, engine = _setup_isolated_db(tmp_path, monkeypatch)
    now = datetime.now(timezone.utc)
    job = _orm_job(
        database,
        job_id="cache_test_1",
        title="Junior GenAI Engineer",
        company="Sarvam AI",
        location="Bengaluru, India",
        job_url="https://boards.greenhouse.io/sarvamai/jobs/123456",
        description=LONG_FRESHER_AI_JD,
        status="DISCOVERED",
        eligibility_status="ELIGIBLE",
        availability_status="OPEN",
        evidence={
            "verification": {
                "state": "OPEN",
                "checked_at": now.isoformat(),
                "expires_at": (now + timedelta(hours=24)).isoformat(),
                "checked_url": "https://boards.greenhouse.io/sarvamai/jobs/123456",
                "reason": "HTTP 200 verified",
            }
        },
    )
    with database.SessionLocal() as db:
        db.add(job)
        db.commit()

    ov1 = store.overview()
    assert ov1["total"] == 1

    # Insert an un-fingerprinted senior role directly; get_db_version must invalidate cache
    # and absent hashes must force fresh assessment overriding stale 'ELIGIBLE'.
    bad_job = _orm_job(
        database,
        job_id="cache_test_2",
        title="Associate Software Engineer – III",
        company="Carelon",
        location="Hyderabad, India",
        job_url="https://www.linkedin.com/jobs/view/4485318622",
        description="Associate Software Engineer - III requiring 5+ years experience in distributed Java systems. " * 3,
        status="READY_TO_APPLY",
        eligibility_status="ELIGIBLE",
        profile_hash=None,
        content_hash=None,
    )
    with database.SessionLocal() as db:
        db.add(bad_job)
        db.commit()

    ov2 = store.overview()
    assert ov2["total"] == 1
    assert ov2["excluded"] >= 1
    engine.dispose()


def test_availability_expiry_at_read_time_and_closed_stays_closed(tmp_path, monkeypatch):
    database, dashboard_api, store, _, engine = _setup_isolated_db(tmp_path, monkeypatch)
    past = datetime.now(timezone.utc) - timedelta(hours=48)
    job_expired_open = _orm_job(
        database,
        job_id="exp_open_1",
        title="AI Engineer",
        company="Sarvam AI",
        location="Bengaluru, India",
        job_url="https://jobs.lever.co/sarvam/11111111-1111-1111-1111-111111111111",
        description=LONG_FRESHER_AI_JD,
        availability_status="OPEN",
        evidence={
            "verification": {
                "state": "OPEN",
                "checked_at": (past - timedelta(hours=12)).isoformat(),
                "expires_at": past.isoformat(),
                "checked_url": "https://jobs.lever.co/sarvam/11111111-1111-1111-1111-111111111111",
                "reason": "Old check",
            }
        },
    )
    job_closed = _orm_job(
        database,
        job_id="closed_1",
        title="LLM Engineer",
        company="Krutrim",
        location="Bengaluru, India",
        job_url="https://jobs.lever.co/krutrim/22222222-2222-2222-2222-222222222222",
        description=LONG_FRESHER_AI_JD,
        availability_status="CLOSED",
        evidence={
            "verification": {
                "state": "CLOSED",
                "checked_at": (past - timedelta(hours=12)).isoformat(),
                "expires_at": None,
                "checked_url": "https://jobs.lever.co/krutrim/22222222-2222-2222-2222-222222222222",
                "reason": "No longer accepting applications",
            }
        },
    )
    with database.SessionLocal() as db:
        db.add(job_expired_open)
        db.add(job_closed)
        db.commit()

    ov = store.overview()
    assert ov["total"] == 0
    api_app = FastAPI()
    api_app.include_router(dashboard_api.create_dashboard_router(store))
    client = TestClient(api_app)
    detail_expired = client.get("/api/dashboard/jobs/exp_open_1").json()
    detail_closed = client.get("/api/dashboard/jobs/closed_1").json()
    assert detail_expired["availability_status"] == "UNKNOWN"
    assert detail_closed["availability_status"] == "CLOSED"
    engine.dispose()


def test_user_decisions_applied_dismiss_undo_and_sync(tmp_path, monkeypatch):
    database, dashboard_api, store, _, engine = _setup_isolated_db(tmp_path, monkeypatch)
    now = datetime.now(timezone.utc)
    job = _orm_job(
        database,
        job_id="dec_job_1",
        title="Applied AI Engineer",
        company="Composio",
        location="Bengaluru, India",
        job_url="https://jobs.ashbyhq.com/composio/abc-123-def",
        description=LONG_FRESHER_AI_JD,
        status="DISCOVERED",
        eligibility_status="ELIGIBLE",
        availability_status="OPEN",
        evidence={
            "verification": {
                "state": "OPEN",
                "checked_at": now.isoformat(),
                "expires_at": (now + timedelta(hours=24)).isoformat(),
                "checked_url": "https://jobs.ashbyhq.com/composio/abc-123-def",
                "reason": "HTTP 200 verified",
            }
        },
    )
    with database.SessionLocal() as db:
        db.add(job)
        db.commit()

    api_app = FastAPI()
    api_app.include_router(dashboard_api.create_dashboard_router(store))
    client = TestClient(api_app)

    r_applied = client.post("/api/dashboard/jobs/dec_job_1/applied")
    assert r_applied.status_code == 200
    body_applied = r_applied.json()
    assert body_applied["status"] == "success"
    assert body_applied["record"]["decision"] == "APPLIED"
    detail_applied = client.get("/api/dashboard/jobs/dec_job_1").json()
    assert detail_applied["status"] == "APPLIED"
    assert detail_applied["decision_status"] == "APPLIED"
    assert detail_applied["application_status"] == "SELF_REPORTED"

    # Undo must succeed cleanly without crashing on 'shortlist_ready' column
    r_undo = client.post("/api/dashboard/jobs/dec_job_1/undo")
    assert r_undo.status_code == 200
    detail_after_undo = client.get("/api/dashboard/jobs/dec_job_1").json()
    assert detail_after_undo.get("decision_status") in (None, "NONE")
    assert detail_after_undo["status"] == "READY_TO_APPLY"
    assert detail_after_undo.get("application_status") in (None, "NOT_APPLIED")

    r_dismiss = client.post("/api/dashboard/jobs/dec_job_1/dismiss")
    assert r_dismiss.status_code == 200
    assert r_dismiss.json()["record"]["decision"] == "DISMISSED"

    # Batch decision sync merges cleanly and lists decisions
    r_sync = client.post(
        "/api/dashboard/user/decisions/sync",
        json={
            "decisions": [
                {
                    "job_id": "dec_job_1",
                    "decision": "APPLIED",
                    "updated_at": (now + timedelta(minutes=5)).isoformat(),
                }
            ]
        },
    )
    assert r_sync.status_code == 200
    r_list = client.get("/api/dashboard/user/decisions")
    assert r_list.status_code == 200
    items = r_list.json()["decisions"]
    assert any(x["job_id"] == "dec_job_1" and x["decision"] == "APPLIED" for x in items)
    engine.dispose()


def test_dashboard_export_shards_and_honest_contact_provenance(tmp_path, monkeypatch):
    import modules.dashboard_export as dashboard_export

    database, _, _, db_file, engine = _setup_isolated_db(tmp_path, monkeypatch)
    now = datetime.now(timezone.utc)
    long_desc = (LONG_FRESHER_AI_JD + " ") * 4
    job = _orm_job(
        database,
        job_id="exp_shard_01",
        title="GenAI Engineer",
        company="Sarvam AI",
        location="Bengaluru, India",
        job_url="https://boards.greenhouse.io/sarvamai/jobs/999999",
        description=long_desc.strip(),
        availability_status="OPEN",
        evidence={
            "verification": {
                "state": "OPEN",
                "checked_at": now.isoformat(),
                "expires_at": (now + timedelta(hours=24)).isoformat(),
                "checked_url": "https://boards.greenhouse.io/sarvamai/jobs/999999",
                "reason": "HTTP 200",
            }
        },
    )
    lead = database.HROutreach(
        job_id="exp_shard_01",
        company="FakeCo",
        recruiter_name="Jane Doe",
        recruiter_title="Talent Partner",
        recruiter_linkedin="https://www.google.com/search?q=Sarvam+AI+Recruiter",
        email="talent@fakeco.example",
        verification_status="PUBLIC_SOURCE",
        status="READY_TO_SEND",
        source_url="https://www.google.com/search?q=Sarvam+AI+Recruiter",
        email_subject="Early-career AI engineering enquiry",
        email_body="Hello team, reaching out regarding GenAI roles.",
    )
    with database.SessionLocal() as db:
        db.add(job)
        db.add(lead)
        db.commit()

    out_dir = tmp_path / "public_data"
    jobs, _ov = dashboard_export.sync_jobs(database=db_file, output_dirs=[out_dir])
    assert len(jobs) == 1
    assert (out_dir / "manifest.json").exists()
    manifest = json.loads((out_dir / "manifest.json").read_text(encoding="utf-8"))
    assert "ex" in manifest["detail_shards"]
    assert manifest["counts"]["verified"] == 1
    assert (out_dir / "details" / "ex.json").exists()
    detail_shard = json.loads((out_dir / "details" / "ex.json").read_text(encoding="utf-8"))
    assert detail_shard["exp_shard_01"]["description"] == long_desc.strip()
    assert json.loads((out_dir / "candidate_profile.json").read_text(encoding="utf-8")) == {"requires_connection": True}
    sessions_payload = json.loads((out_dir / "sessions.json").read_text(encoding="utf-8"))
    assert sessions_payload["requires_connection"] is True and not sessions_payload.get("items")

    discovery = json.loads((out_dir / "discovery.json").read_text(encoding="utf-8"))
    fake_contacts = [c for c in discovery["contacts"] if c.get("company") == "FakeCo"]
    assert len(fake_contacts) == 1
    assert fake_contacts[0]["verification_status"] == "UNVERIFIED"
    assert fake_contacts[0].get("linkedin", "") == ""
    engine.dispose()


def test_firestore_publish_diff_and_delete(tmp_path, monkeypatch):
    import modules.firestore_store as firestore_store

    monkeypatch.setattr(firestore_store, "get_service_account_token", lambda **kw: "fake-token")
    posted_batches = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith(":commit"):
            payload = json.loads(request.content.decode("utf-8"))
            posted_batches.append(payload["writes"])
            return httpx.Response(200, json={"writeResults": []})
        return httpx.Response(404, json={"error": "not found"})

    bundle = {
        "overview": {"total": 1, "needs_review": 0, "excluded": 0},
        "manifest": {"generated_at": "2026-11-26T00:00:00+00:00", "jobs_count": 1},
        "all_public_jobs": [
            {
                "id": 1,
                "job_id": "fs_job_1",
                "title": "GenAI Engineer",
                "company": "Sarvam AI",
                "shortlist_ready": True,
                "eligibility_status": "ELIGIBLE",
                "availability_status": "OPEN",
                "fit_score": 88.5,
                "description": "Full JD text",
            }
        ],
        "detail_map": {"fs_job_1": {"job_id": "fs_job_1", "description": "Full JD text"}},
        "discovery": {"sources": [], "updates": []},
        "walkins": {"items": []},
        "organizations": {"items": []},
        "hr_leads": {"items": []},
    }
    state_file = tmp_path / "sync_state.json"
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        res1 = firestore_store.publish_bundle_to_firestore(
            bundle, project_id="test-proj", state_path=state_file, client=client
        )
        assert res1["status"] == "published"
        assert res1["writes"] > 0
        assert res1["deletes"] == 0

        res2 = firestore_store.publish_bundle_to_firestore(
            bundle, project_id="test-proj", state_path=state_file, client=client
        )
        assert res2["writes"] == 0
        assert res2["deletes"] == 0

        bundle["all_public_jobs"] = []
        bundle["detail_map"] = {}
        res3 = firestore_store.publish_bundle_to_firestore(
            bundle, project_id="test-proj", state_path=state_file, client=client
        )
        assert res3["deletes"] == 2
        assert any("delete" in w for w in posted_batches[-1])


def test_walkin_policy_dork_and_telegram_hardening(tmp_path, monkeypatch):
    from modules.announcement_discovery import TelegramPosts
    from modules.candidate import load_candidate_profile
    from modules.evidence_discovery import Page
    from modules.job_policy import is_valid_job_url
    from modules.job_scout import scrape_via_duckduckgo_dorks
    from modules.opportunity_policy import assess_opportunity
    from modules.walkin_scout import structured_events

    profile = load_candidate_profile()

    # Walk-in scout must NOT turn hackathons or generic career blog posts into walk-in drives
    page = Page("https://www.paloaltonetworks.com/blog/2026/11/hackathon-bengaluru")
    page.feed(
        "<html><head><title>Palo Alto Networks Engineering Hackathon Bengaluru</title></head>"
        "<body><h1>Palo Alto Networks Engineering Hackathon Bengaluru</h1>"
        "<p>Join our annual cybersecurity hackathon career blog post on November 28, 2026 in Bengaluru.</p>"
        "</body></html>"
    )
    assert structured_events({"company": "Palo Alto Networks"}, page) == []

    # Policy must reject level III, Graphic Designer, and aggregator URLs
    assert not is_valid_job_url("https://ottoroles.com/jobs/ai-engineer/singapore")
    senior_iii = assess_opportunity(
        {"title": "Associate Software Engineer – III", "company": "Carelon", "description": "Python AI Engineer"},
        profile,
    )
    assert senior_iii["status"] == "INELIGIBLE"

    designer = assess_opportunity(
        {"title": "Graphic Designer", "company": "Studio", "description": "Photoshop Illustrator branding"},
        profile,
    )
    assert designer["status"] == "INELIGIBLE"

    # DDG dork parser un-swaps Company - Role and skips ottoroles/SEO junk
    import types

    class FakeDDGS:
        def text(self, q, max_results=10):
            return [
                {
                    "title": "Drivetrain - Engineering Intern – Gen AI for FP&A Platform",
                    "href": "https://jobs.lever.co/drivetrain/bc1c17bc-86ac-4f00-a1e3-0eb85aae4fdc",
                    "body": "Gen AI Engineering Intern in Bengaluru",
                },
                {
                    "title": "2 days ago · 102 live AI Engineer openings in Singapore",
                    "href": "https://ottoroles.com/jobs/ai-engineer/singapore",
                    "body": "Updated daily by Otto Roles",
                },
            ]

    fake_mod = types.SimpleNamespace(DDGS=FakeDDGS)
    monkeypatch.setitem(sys.modules, "duckduckgo_search", fake_mod)
    monkeypatch.setitem(sys.modules, "ddgs", fake_mod)
    leads, _rep = asyncio.run(scrape_via_duckduckgo_dorks(max_results=5))
    assert len(leads) == 9
    assert all(l.company == "Drivetrain" and "Engineering Intern" in l.title and "ottoroles" not in l.source_url for l in leads)

    # TelegramPosts extracts numeric message IDs and before= pagination hints
    tg_html = """
    <div class="tgme_widget_message_wrap" data-post="Jobs204/4512">
      <div class="tgme_widget_message_text">AI Engineer Intern @ Acme https://jobs.lever.co/acme/1111</div>
      <a class="tgme_widget_message_date" href="https://t.me/Jobs204/4512"><time datetime="2026-11-26T06:00:00+00:00"></time></a>
    </div>
    <a class="tme_messages_more" href="/s/Jobs204?before=4512">Load more</a>
    """
    parser = TelegramPosts(tg_html)
    assert len(parser.posts) == 1
    assert parser.posts[0]["message_id"] == 4512
    assert 4512 in parser.page_hints


def test_ats_verification_lever_greenhouse_and_ashby(monkeypatch):
    from modules.url_validator import check_url_health

    async def no_dns(url):
        return None

    monkeypatch.setattr("modules.url_validator.resolve_public_host", no_dns)
    jd = LONG_FRESHER_AI_JD * 2

    lever_posting = (
        '<script type="application/ld+json">'
        + json.dumps({
            "@type": "JobPosting",
            "title": "Engineering Intern – Gen AI for FP&amp;A Platform",
            "hiringOrganization": {"name": "Drivetrain"},
            "description": jd,
        })
        + '</script><a href="https://jobs.lever.co/drivetrain/uuid-1/apply">Apply for this job</a>'
    )
    lever_apply = '<input name="email" type="email"><input name="name"><input type="file" name="resume">'

    gh_posting = (
        '<script type="application/ld+json">'
        + json.dumps({
            "@type": "JobPosting",
            "title": "Junior GenAI Engineer",
            "hiringOrganization": {"name": "Sarvam AI"},
            "description": jd,
        })
        + '</script><input id="first_name" aria-label="First Name"><input id="email" aria-label="Email"><input id="resume" type="file">'
    )

    ashby_html = (
        '<script type="application/ld+json">'
        + json.dumps({
            "@type": "JobPosting",
            "title": "Junior AI Engineer",
            "hiringOrganization": {"name": "Baseten"},
            "description": jd,
        })
        + '</script><script>window.__appData={"posting":{"isListed":true}};</script>'
    )
    gql_open = {
        "data": {
            "jobPosting": {
                "id": "11111111-1111-1111-1111-111111111111",
                "isListed": True,
                "applicationForm": {
                    "sections": [{
                        "fieldEntries": [
                            {"field": {"type": "String", "path": "_systemfield_name", "title": "Name", "isDeactivated": False}},
                            {"field": {"type": "Email", "path": "_systemfield_email", "title": "Email", "isDeactivated": False}},
                            {"field": {"type": "File", "path": "_systemfield_resume", "title": "Resume", "isDeactivated": False}},
                        ]
                    }]
                },
            }
        }
    }

    def handler(request: httpx.Request) -> httpx.Response:
        u = str(request.url)
        if u.endswith("/apply"):
            return httpx.Response(200, text=lever_apply)
        if "jobs.lever.co" in u:
            return httpx.Response(200, text=lever_posting)
        if "job-boards.greenhouse.io" in u:
            return httpx.Response(200, text=gh_posting)
        if "non-user-graphql" in u:
            return httpx.Response(200, json=gql_open)
        if "jobs.ashbyhq.com" in u:
            return httpx.Response(200, text=ashby_html)
        return httpx.Response(404, text="Not found")

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            r_lever = await check_url_health(
                "https://jobs.lever.co/drivetrain/uuid-1",
                expected_title="Engineering Intern – Gen AI for FP&A Platform",
                expected_company="Drivetrain",
                client=client,
            )
            r_gh = await check_url_health(
                "https://job-boards.greenhouse.io/sarvamai/jobs/12345",
                expected_title="Junior GenAI Engineer",
                expected_company="Sarvam AI",
                client=client,
            )
            r_ashby = await check_url_health(
                "https://jobs.ashbyhq.com/baseten/11111111-1111-1111-1111-111111111111",
                expected_title="Junior AI Engineer",
                expected_company="Baseten",
                client=client,
            )
            return r_lever, r_gh, r_ashby

    r_lever, r_gh, r_ashby = asyncio.run(scenario())
    assert r_lever["availability_state"] == "OPEN" and r_lever["application_route_verified"] is True
    assert r_gh["availability_state"] == "OPEN" and r_gh["application_route_verified"] is True
    assert r_ashby["availability_state"] == "OPEN" and r_ashby["application_route_verified"] is True


def test_firestore_empty_sa_fallback_and_url_policy_hardening(tmp_path, monkeypatch):
    import modules.firestore_store as fs
    from modules.candidate import load_candidate_profile
    from modules.job_policy import is_valid_job_url
    from modules.opportunity_policy import assess_opportunity
    from modules.snapshot_publication import ensure_static_bundle
    from modules.vacancy_contract import specific_posting_url
    from modules.vacancy_identity import unswap_title_company

    # 0-byte SA file must not raise JSONDecodeError; falls back cleanly to CLI token
    empty_sa = tmp_path / "firebase-service-account.json"
    empty_sa.write_text("", encoding="utf-8")
    cli_cfg = tmp_path / "firebase-tools.json"
    cli_cfg.write_text(json.dumps({"tokens": {"access_token": "cli-tok-123", "expires_at": 9999999999000}}), encoding="utf-8")
    monkeypatch.setattr(fs, "DEFAULT_SA_PATH", empty_sa)
    monkeypatch.setenv("FIREBASE_TOOLS_CONFIG", str(cli_cfg))
    monkeypatch.delenv("FIREBASE_ACCESS_TOKEN", raising=False)
    monkeypatch.delenv("FIRESTORE_EMULATOR_HOST", raising=False)
    monkeypatch.setitem(fs._token_cache, "token", None)
    assert fs.get_service_account_token() == "cli-tok-123"

    # Non-job blogs, SEO directories, Product Designer, and swapped rows
    for bad_url in (
        "https://www.weekday.works/jobs/data-science-jobs-in-pune",
        "https://www.imdb.com/list/ls026974463/",
        "https://www.5newsonline.com/article/news/elections",
        "https://together.ai/blog/road-to-together-compiler",
        "https://www.technource.com/hire-ai-developers",
    ):
        assert not is_valid_job_url(bad_url)
        assert not specific_posting_url(bad_url)

    assert assess_opportunity({"title": "Product Designer", "company": "Baseten", "description": "Python AI"}, load_candidate_profile())["status"] == "INELIGIBLE"
    assert unswap_title_company("Keka HR Payroll Software", "Visual / UI Designer") == ("Visual / UI Designer", "Keka HR Payroll Software")

    build_id = ensure_static_bundle()
    rel_html = (ROOT / "firebase_deploy/release/index.html").read_text(encoding="utf-8")
    assert f"workspace.js?v={build_id}" in rel_html
    assert f"workspace.css?v={build_id}" in rel_html
