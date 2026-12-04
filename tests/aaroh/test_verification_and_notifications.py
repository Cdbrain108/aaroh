"""Tests for continuous post verification, dual safe_public_get, and Mail/Telegram notifications."""
from __future__ import annotations

import asyncio

from aaroh.autorun import AutoRunSupervisor
from aaroh.checkpointer import SqliteCheckpointSaver
from aaroh.mail_mcp import default_mail_digest_config
from aaroh.models import ApplyUrlVerificationStatus, ListingVerificationStatus, NormalizedPosting, ProfileInput
from aaroh.post_verifier import reverify_oldest_postings
from aaroh.safety import safe_public_get
from aaroh.storage import AarohLedger


def test_reverify_oldest_postings_updates_open_closed_and_timestamps(monkeypatch):
    ledger = AarohLedger(":memory:")
    ledger.upsert_jobs_direct([
        NormalizedPosting(
            job_id="ver:open-old",
            source_id="feed:arbeitnow",
            company_id="co-1",
            company="Aster AI",
            company_domain="aster.ai",
            title="AI Engineer",
            location="Bengaluru",
            official_apply_url="https://jobs.lever.co/aster/open-1",
            source_url="https://jobs.lever.co/aster/open-1",
            listing_verification=ListingVerificationStatus.UNVERIFIED_LEAD,
            apply_url_verification=ApplyUrlVerificationStatus.PORTAL_IMPORT,
        ),
        NormalizedPosting(
            job_id="ver:dead-404",
            source_id="feed:arbeitnow",
            company_id="co-2",
            company="OldCorp",
            company_domain="oldcorp.com",
            title="ML Engineer",
            location="Pune",
            official_apply_url="https://jobs.lever.co/oldcorp/closed-1",
            source_url="https://jobs.lever.co/oldcorp/closed-1",
            listing_verification=ListingVerificationStatus.VERIFIED_OPEN,
            apply_url_verification=ApplyUrlVerificationStatus.VERIFIED_OFFICIAL,
        ),
    ])

    class _FakeResp:
        def __init__(self, status_code: int, text: str = ""):
            self.status_code = status_code
            self.text = text

    async def _fake_get(client, url: str, **kwargs):
        if "open-1" in url:
            return _FakeResp(200, '<html><script type="application/ld+json">{"datePosted":"2026-12-03T10:00:00Z"}</script>Apply now</html>')
        return _FakeResp(404, "Job not found")

    monkeypatch.setattr("aaroh.post_verifier.safe_public_get", _fake_get)
    res = asyncio.run(reverify_oldest_postings(ledger, limit=10))
    assert res == {"checked": 2, "verified_open": 1, "closed": 1}

    by_id = {j["job_id"]: j for j in ledger.list_jobs_with_details()}
    assert by_id["ver:open-old"]["listing_verification"] == "verified_open"
    assert by_id["ver:open-old"]["apply_url_verification"] == "verified_official"
    assert by_id["ver:open-old"]["posted_at"] == "2026-12-03T10:00:00Z"
    assert by_id["ver:open-old"]["last_checked_at"]
    assert by_id["ver:dead-404"]["listing_verification"] == "closed"
    assert by_id["ver:dead-404"]["active"] is False
    ledger.close()


def test_mail_auto_enable_and_autorun_notification_verification_hooks(tmp_path, monkeypatch):
    monkeypatch.setenv("DRY_RUN", "false")
    monkeypatch.setenv("GMAIL_SMTP_USER", "candidate@example.com")
    monkeypatch.setenv("GMAIL_SMTP_APP_PASSWORD", "app-pass-12345678")
    cfg = default_mail_digest_config()
    assert cfg["enabled"] is True
    assert cfg["next_send_at"]

    monkeypatch.setenv("TG_BOT_TOKEN", "12345:fake-token")
    monkeypatch.setenv("TG_CHAT_ID", "99999")

    ledger = AarohLedger(tmp_path / "notif_test.sqlite")
    ledger.save_profile(ProfileInput(roles=["AI Engineer"], skills=["Python"], locations=["Bengaluru"]))
    sup = AutoRunSupervisor(ledger, SqliteCheckpointSaver(ledger.db_path), tmp_path / "missing_legacy.sqlite", demo=False)
    sup.configure(interval_minutes=60)
    sup.state["include_v2_ats"] = False

    calls = {"verify": 0, "tg": 0}

    async def _fake_crawl_all(ld, prof, *, cities=None):
        return {"crawled_total": 0}

    async def _fake_verify(ld, *, limit=25):
        calls["verify"] += 1
        return {"checked": 3, "verified_open": 3, "closed": 0}

    async def _fake_tg(ld, leg):
        calls["tg"] += 1
        return {"status": "sent"}

    monkeypatch.setattr("aaroh.multi_source_crawler.crawl_all_sources", _fake_crawl_all)
    monkeypatch.setattr("aaroh.post_verifier.reverify_oldest_postings", _fake_verify)
    monkeypatch.setattr("aaroh.legacy_bridge.send_telegram_digest", _fake_tg)

    st = asyncio.run(sup.run_once(include_legacy=False))
    assert st["last_status"] == "completed"
    assert calls["verify"] == 1
    assert calls["tg"] == 1
    assert st["last_summary"]["verified_checked"] == 3
    assert st["last_summary"]["verified_open"] == 3
    assert st["last_summary"]["telegram_status"] == "sent"
    ledger.close()


def test_safe_public_get_rejects_empty_url():
    import pytest
    with pytest.raises(ValueError):
        asyncio.run(safe_public_get(""))
