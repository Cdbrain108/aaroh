import pytest
import asyncio
from unittest.mock import AsyncMock, patch, MagicMock
from modules.url_validator import check_url_health, audit_and_update_job_availability
from db.database import SessionLocal, JobPosting, upsert_job
import uuid


def test_url_health_404_marks_closed():
    async def _run():
        mock_resp = MagicMock()
        mock_resp.status_code = 404
        mock_resp.url = "https://boards.greenhouse.io/openai/jobs/999999"

        mock_client = AsyncMock()
        mock_client.get.return_value = mock_resp

        res = await check_url_health("https://boards.greenhouse.io/openai/jobs/999999", client=mock_client)
        assert res["availability_state"] == "CLOSED"
        assert res["is_active"] is False

    asyncio.run(_run())


def test_url_health_403_marks_blocked_not_closed():
    async def _run():
        mock_resp = MagicMock()
        mock_resp.status_code = 403
        mock_resp.url = "https://www.linkedin.com/jobs/view/123456"

        mock_client = AsyncMock()
        mock_client.get.return_value = mock_resp

        res = await check_url_health("https://www.linkedin.com/jobs/view/123456", client=mock_client)
        assert res["availability_state"] == "BLOCKED"
        # Blocked by WAF should NOT discard active requisition
        assert res["is_active"] is True

    asyncio.run(_run())


def test_url_health_login_redirect_marks_needs_login():
    async def _run():
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.url = "https://www.linkedin.com/login?from=jobs"
        mock_resp.text = "<html><title>LinkedIn Login</title><body>Please log in</body></html>"

        mock_client = AsyncMock()
        mock_client.get.return_value = mock_resp

        res = await check_url_health("https://www.linkedin.com/jobs/view/123", client=mock_client)
        assert res["availability_state"] == "NEEDS_LOGIN"
        assert res["is_active"] is True

    asyncio.run(_run())


def test_url_health_expired_marker_marks_closed():
    async def _run():
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.url = "https://jobs.lever.co/company/req123"
        mock_resp.text = "<html><title>AI Engineer</title><body>This position is no longer open. Thank you!</body></html>"

        mock_client = AsyncMock()
        mock_client.get.return_value = mock_resp

        res = await check_url_health("https://jobs.lever.co/company/req123", client=mock_client)
        assert res["availability_state"] == "CLOSED"
        assert res["is_active"] is False

    asyncio.run(_run())


def test_audit_preserves_sticky_status_and_never_deletes():
    async def _run():
        jid = f"test_audit_{uuid.uuid4().hex[:8]}"
        job_dict = {
            "job_id": jid,
            "title": "Generative AI Architect",
            "company": "Anthropic AI",
            "job_url": "https://example.com/closed_job",
            "status": "APPROVED_BY_USER",
            "description": "Full description with more than 200 characters to pass length requirements comfortably. Building agentic workflows with LangGraph, LLMs, and Python. Full-time role."
        }
        upsert_job(job_dict)

        mock_validated = [{
            "job_id": jid,
            "url_health": {
                "availability_state": "CLOSED",
                "reason": "Detected expired marker"
            }
        }]

        db = SessionLocal()
        initial_count = db.query(JobPosting).count()
        db.close()

        with patch("modules.url_validator.batch_validate_jobs", return_value=mock_validated):
            audit_res = await audit_and_update_job_availability(concurrency=2)

        db = SessionLocal()
        try:
            final_count = db.query(JobPosting).count()
            assert final_count == initial_count

            saved = db.query(JobPosting).filter(JobPosting.job_id == jid).first()
            assert saved is not None
            assert saved.availability_status == "CLOSED"
            assert saved.status == "APPROVED_BY_USER"
        finally:
            db.query(JobPosting).filter(JobPosting.job_id == jid).delete()
            db.commit()
            db.close()

    asyncio.run(_run())
