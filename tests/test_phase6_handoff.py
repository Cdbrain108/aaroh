import pytest
import uuid
from datetime import datetime, timedelta
from db.database import (
    SessionLocal,
    JobPosting,
    ApplicationSession,
    enqueue_application_session,
    claim_next_application_session,
    update_application_session_status,
    get_queued_application_sessions,
    upsert_job,
)


@pytest.fixture
def test_job():
    jid = f"test_handoff_{uuid.uuid4().hex[:8]}"
    job_dict = {
        "job_id": jid,
        "title": "Generative AI Engineer",
        "company": "DeepMind Partner Labs",
        "job_url": "https://example.com/apply/genai",
        "status": "READY_TO_APPLY",
        "selection_score": 92.0,
        "description": "Building agentic workflows with LangGraph, LLMs, and Python. Full-time role."
    }
    from factories import verified_job
    upsert_job(verified_job(job_id=jid))
    yield jid
    # Cleanup
    db = SessionLocal()
    try:
        db.query(ApplicationSession).filter(ApplicationSession.job_id == jid).delete()
        db.query(JobPosting).filter(JobPosting.job_id == jid).delete()
        db.commit()
    finally:
        db.close()


def test_enqueue_application_session_creates_queued_record(test_job):
    # Enqueue session
    sess = enqueue_application_session(test_job)
    assert sess is not None
    assert sess["job_id"] == test_job
    assert sess["status"] == "QUEUED"
    assert "sess_" in sess["session_id"]

    # Verify JobPosting was marked APPROVED_BY_USER and QUEUED
    db = SessionLocal()
    try:
        j = db.query(JobPosting).filter(JobPosting.job_id == test_job).first()
        assert j is not None
        assert j.status == "APPROVED_BY_USER"
        assert j.application_status == "QUEUED"
    finally:
        db.close()


def test_enqueue_duplicate_prevents_duplicate_active_sessions(test_job):
    sess1 = enqueue_application_session(test_job)
    sess2 = enqueue_application_session(test_job)
    assert sess1["session_id"] == sess2["session_id"]

    db = SessionLocal()
    try:
        count = db.query(ApplicationSession).filter(ApplicationSession.job_id == test_job).count()
        assert count == 1
    finally:
        db.close()


def test_claim_next_session_claims_fifo_and_sets_lease(test_job):
    # Temporarily park any pending manual queue items to test FIFO isolation
    db = SessionLocal()
    parked = []
    try:
        parked = [s.session_id for s in db.query(ApplicationSession).filter(ApplicationSession.status.in_(['QUEUED', 'CLAIMED', 'IN_PROGRESS'])).all()]
        if parked:
            db.query(ApplicationSession).filter(ApplicationSession.session_id.in_(parked)).update({'status': 'TEMP_PARKED'}, synchronize_session=False)
            db.commit()
    finally:
        db.close()

    try:
        sess = enqueue_application_session(test_job)
        worker_id = f"worker_test_{uuid.uuid4().hex[:6]}"

        claimed = claim_next_application_session(worker_id=worker_id, lease_seconds=60)
        assert claimed is not None
        assert claimed["session_id"] == sess["session_id"]
        assert claimed["status"] == "CLAIMED"
        assert claimed["worker_id"] == worker_id
        assert claimed["lease_expires_at"] is not None

        # Next claim should return None since queue is drained
        next_claim = claim_next_application_session(worker_id="worker_other")
        # If other jobs are in the db, it may return them, but not this job
        if next_claim:
            assert next_claim["session_id"] != sess["session_id"]
    finally:
        if parked:
            db_restore = SessionLocal()
            try:
                db_restore.query(ApplicationSession).filter(ApplicationSession.session_id.in_(parked)).update({'status': 'QUEUED'}, synchronize_session=False)
                db_restore.commit()
            finally:
                db_restore.close()


def test_update_session_status_transitions_to_staged_and_confirmed(test_job):
    sess = enqueue_application_session(test_job)
    worker_id = "test_worker_transitions"
    claimed = claim_next_application_session(worker_id=worker_id)
    sid = sess["session_id"]

    # Transition to STAGED
    staged = update_application_session_status(sid, "STAGED", {"note": "Form pre-filled in visible Chrome"})
    assert staged["status"] == "STAGED"

    db = SessionLocal()
    try:
        j = db.query(JobPosting).filter(JobPosting.job_id == test_job).first()
        assert j.status == "PAUSED_FOR_HUMAN_REVIEW"
        assert j.application_status == "STAGED"
    finally:
        db.close()

    # Transition to CONFIRMED_SUBMITTED
    confirmed = update_application_session_status(sid, "CONFIRMED_SUBMITTED", {"receipt_id": "REC-9988", "confirmation_source":"employer_page", "receipt_url":"https://example.com/confirmation"})
    assert confirmed["status"] == "CONFIRMED_SUBMITTED"

    db = SessionLocal()
    try:
        j = db.query(JobPosting).filter(JobPosting.job_id == test_job).first()
        assert j.status == "APPLIED_SUCCESSFULLY"
        assert j.application_status == "APPLIED_CONFIRMED"
    finally:
        db.close()
