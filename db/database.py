import os
import json
from datetime import datetime
from typing import List, Optional, Dict, Any
from sqlalchemy import (
    create_engine, Column, Integer, String, Text, Float, Boolean, DateTime, Index
)
from sqlalchemy.orm import declarative_base, sessionmaker, Session
from modules.job_serialization import json_object, string_list

# Base directory paths
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_DIR = os.path.join(BASE_DIR, "db")
os.makedirs(DB_DIR, exist_ok=True)
DB_PATH = os.getenv("AUTOAPPLY_DB_PATH", os.path.join(DB_DIR, "jobs_ledger.sqlite"))
os.makedirs(os.path.dirname(os.path.abspath(DB_PATH)), exist_ok=True)

DATABASE_URL = f"sqlite:///{DB_PATH}"

from sqlalchemy import event

engine = create_engine(
    DATABASE_URL,
    connect_args={"check_same_thread": False, "timeout": 30},
    echo=False
)


@event.listens_for(engine, "connect")
def set_sqlite_pragma(dbapi_connection, connection_record):
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA synchronous=NORMAL")
    cursor.execute("PRAGMA busy_timeout=30000")
    cursor.close()


SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


class JobPosting(Base):
    __tablename__ = "jobs_ledger"

    id = Column(Integer, primary_key=True, index=True)
    job_id = Column(String(128), unique=True, index=True, nullable=False)
    title = Column(String(255), nullable=False)
    company = Column(String(255), nullable=False)
    location = Column(String(255), nullable=False)
    job_url = Column(Text, nullable=False)
    posting_identity = Column(Text, index=True)
    portal = Column(String(64), default="LinkedIn")  # LinkedIn, Naukri, Indeed, Web Signal
    description = Column(Text, nullable=True)
    date_posted = Column(String(128), nullable=True)
    
    # 4-factor scoring components
    selection_score = Column(Float, default=0.0)      # 0-100% total
    freshness_score = Column(Float, default=0.0)      # 30% weight
    experience_fit_score = Column(Float, default=0.0) # 25% weight
    stack_overlap_score = Column(Float, default=0.0)  # 30% weight
    friction_score = Column(Float, default=0.0)       # 15% weight
    
    matching_projects = Column(Text, default="[]")    # JSON list of project names
    tailored_pitch = Column(Text, nullable=True)
    missing_skills = Column(Text, default="[]")       # JSON or comma-separated list of missing skills
    crackability = Column(String(64), default="CRACKABLE_WITH_PREP") # PERFECTLY_CRACKABLE, CRACKABLE_WITH_PREP, SENIORITY_TRAP
    gap_analysis = Column(Text, nullable=True)        # Strict checker assessment
    status = Column(String(64), default="DISCOVERED")  # DISCOVERED, READY_TO_APPLY, APPLIED_SUCCESSFULLY, PAUSED_FOR_HUMAN_REVIEW, SKIPPED_LOW_ODDS, FAILED, NEEDS_DETAILS
    application_steps_completed = Column(Integer, default=0)
    
    # Audit & Truthfulness metadata (Phase 1 Additive)
    raw_snippet = Column(Text, nullable=True)
    lead_only = Column(Boolean, default=False)
    description_source = Column(String(64), default="snippet")  # jobspy, page_fetch, snippet
    description_fetched_at = Column(DateTime, nullable=True)
    posted_at = Column(DateTime, nullable=True)
    posted_at_precision = Column(String(32), default="unknown")
    first_seen_at = Column(DateTime, default=datetime.utcnow)
    last_seen_at = Column(DateTime, default=datetime.utcnow)
    canonical_requisition_id = Column(String(128), nullable=True)
    source_urls = Column(Text, default="[]")
    content_hash = Column(String(64), nullable=True)
    extractor_version = Column(String(32), default="v1")
    
    # Multi-state separation (Architecture Recommendation 1)
    intake_status = Column(String(64), default="DISCOVERED")     # DISCOVERED, NEEDS_DETAILS, UNVERIFIED
    eligibility_status = Column(String(64), default="NEEDS_REVIEW") # ELIGIBLE, INELIGIBLE, NEEDS_REVIEW
    availability_status = Column(String(64), default="UNKNOWN")  # OPEN, CLOSED, BLOCKED, UNKNOWN, NEEDS_LOGIN
    decision_status = Column(String(64), default="NONE")         # NONE, APPROVED, REJECTED, ARCHIVED
    application_status = Column(String(64), default="NOT_APPLIED") # NOT_APPLIED, QUEUED, STAGED, APPLIED_CONFIRMED, FAILED

    country = Column(String(128), nullable=True)
    region = Column(String(128), nullable=True)
    remote_type = Column(String(64), default="unknown")
    remote_scope_text = Column(Text, nullable=True)
    visa_sponsorship = Column(String(32), default="UNKNOWN")
    visa_evidence = Column(Text, nullable=True)
    relocation_support = Column(String(32), default="UNKNOWN")
    work_auth_required_text = Column(Text, nullable=True)
    salary_min = Column(Float, nullable=True)
    salary_max = Column(Float, nullable=True)
    salary_currency = Column(String(32), nullable=True)
    salary_period = Column(String(32), nullable=True)
    track = Column(String(32), default="unknown")
    experience_range_raw = Column(String(128), nullable=True)
    evidence = Column(Text, default="{}")
    matched_skills = Column(Text, default="[]")
    score_explanation = Column(Text, default="{}")
    availability_checked_at = Column(DateTime, nullable=True)
    availability_expires_at = Column(DateTime, nullable=True)
    eligibility_reason = Column(Text, nullable=True)
    profile_hash = Column(String(64), nullable=True)

    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    __table_args__ = (
        Index("idx_status_score", "status", "selection_score"),
    )

    def to_dict(self) -> Dict[str, Any]:
        ms = string_list(self.missing_skills)
        matched_sk = string_list(self.matched_skills)
        s_urls = string_list(self.source_urls, comma_separated=False)

        return {
            "id": self.id,
            "job_id": self.job_id,
            "title": self.title,
            "company": self.company,
            "location": self.location,
            "job_url": self.job_url,
            "portal": self.portal,
            "description": self.description or "",
            "date_posted": self.date_posted or "Date Unknown",
            "fit_score": round(self.selection_score or 0.0, 1),
            "selection_score": round(self.selection_score or 0.0, 1),
            "freshness_score": round(self.freshness_score or 0.0, 1),
            "experience_fit_score": round(self.experience_fit_score or 0.0, 1),
            "stack_overlap_score": round(self.stack_overlap_score or 0.0, 1),
            "friction_score": round(self.friction_score or 0.0, 1),
            "matched_skills": matched_sk,
            "matching_projects": string_list(self.matching_projects),
            "tailored_pitch": self.tailored_pitch or "",
            "missing_skills": ms,
            "crackability": self.crackability or "CRACKABLE_WITH_PREP",
            "gap_analysis": self.gap_analysis or "",
            "status": self.status,
            "application_steps_completed": self.application_steps_completed,
            "lead_only": bool(self.lead_only),
            "description_source": self.description_source or "snippet",
            "canonical_requisition_id": self.canonical_requisition_id or "",
            "source_urls": s_urls,
            "intake_status": self.intake_status or "DISCOVERED",
            "eligibility_status": self.eligibility_status or "NEEDS_REVIEW",
            "availability_status": self.availability_status or "UNKNOWN",
            "decision_status": self.decision_status or "NONE",
            "application_status": self.application_status or "NOT_APPLIED",
            "country": self.country or "Unknown",
            "region": getattr(self, "region", None) or "",
            "remote_type": self.remote_type or "unknown",
            "remote_scope_text": getattr(self, "remote_scope_text", None) or "",
            "visa_sponsorship": getattr(self, "visa_sponsorship", None) or "UNKNOWN",
            "visa_evidence": getattr(self, "visa_evidence", None) or "",
            "salary_min": getattr(self, "salary_min", None),
            "salary_max": getattr(self, "salary_max", None),
            "salary_currency": getattr(self, "salary_currency", None),
            "track": getattr(self, "track", None) or "",
            "experience_range_raw": self.experience_range_raw,
            "evidence": json_object(self.evidence),
            "score_explanation": json_object(self.score_explanation),
            "eligibility_reason": self.eligibility_reason,
            "profile_hash": self.profile_hash,
            "posted_at": self.posted_at.isoformat() if self.posted_at else None,
            "posted_at_precision": self.posted_at_precision,
            "availability_checked_at": self.availability_checked_at.isoformat() if self.availability_checked_at else None,
            "availability_expires_at": self.availability_expires_at.isoformat() if self.availability_expires_at else None,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }


class SourceRunReportModel(Base):
    __tablename__ = "source_run_reports"

    id = Column(Integer, primary_key=True, index=True)
    run_id = Column(String(64), index=True, nullable=False)
    source = Column(String(64), index=True, nullable=False)
    machine = Column(String(32), default="pc")
    query_json = Column(Text, default="{}")
    rows_returned = Column(Integer, default=0)
    leads_ingested = Column(Integer, default=0)
    needs_details_count = Column(Integer, default=0)
    http_errors_count = Column(Integer, default=0)
    error_text = Column(Text, nullable=True)
    duration_seconds = Column(Float, default=0.0)
    blocked = Column(Boolean, default=False)
    created_at = Column(DateTime, default=datetime.utcnow)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "run_id": self.run_id,
            "source": self.source,
            "machine": self.machine,
            "query": json.loads(self.query_json) if self.query_json else {},
            "rows_returned": self.rows_returned,
            "leads_ingested": self.leads_ingested,
            "needs_details_count": self.needs_details_count,
            "http_errors_count": self.http_errors_count,
            "error_text": self.error_text,
            "duration_seconds": self.duration_seconds,
            "blocked": self.blocked,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }



class ApplicationSession(Base):
    __tablename__ = "application_sessions"

    id = Column(Integer, primary_key=True, index=True)
    session_id = Column(String(64), unique=True, index=True, nullable=False)
    job_id = Column(String(128), index=True, nullable=False)
    status = Column(String(32), default="QUEUED")  # QUEUED, CLAIMED, IN_PROGRESS, STAGED, CONFIRMED_SUBMITTED, FAILED, CANCELLED
    worker_id = Column(String(64), nullable=True)
    worker_heartbeat_at = Column(DateTime, nullable=True)
    lease_expires_at = Column(DateTime, nullable=True)
    approved_profile_hash = Column(String(64), nullable=True)
    approved_content_hash = Column(String(64), nullable=True)
    approved_resume_sha256 = Column(String(64), nullable=True)
    approved_url = Column(Text, nullable=True)
    approved_by = Column(String(64), nullable=True)
    automatic_url = Column(Text, nullable=True)
    submit_started_at = Column(DateTime, nullable=True)
    control_action = Column(String(32), nullable=True)
    event_log = Column(Text, default="[]")
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    def to_dict(self) -> Dict[str, Any]:
        ev = []
        if self.event_log:
            try:
                ev = json.loads(self.event_log) if self.event_log.startswith("[") else [self.event_log]
            except Exception:
                ev = [self.event_log]
        return {
            "id": self.id,
            "session_id": self.session_id,
            "job_id": self.job_id,
            "status": self.status,
            "worker_id": self.worker_id,
            "worker_heartbeat_at": self.worker_heartbeat_at.isoformat() if self.worker_heartbeat_at else None,
            "lease_expires_at": self.lease_expires_at.isoformat() if self.lease_expires_at else None,
            "approved_profile_hash": self.approved_profile_hash,
            "approved_content_hash": self.approved_content_hash,
            "approved_resume_sha256": self.approved_resume_sha256,
            "approved_url": self.approved_url,
            "approved_by": self.approved_by,
            "control_action": self.control_action,
            "events": ev,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }

class ApplicationHistory(Base):
    __tablename__ = "application_history"

    id = Column(Integer, primary_key=True, index=True)
    job_id = Column(String(128), index=True, nullable=False)
    session_id = Column(String(64), index=True, nullable=True)
    command_id = Column(String(64), index=True, nullable=True)
    event_type = Column(String(64), nullable=False)  # APPROVED, QUEUED, STAGED, CONFIRMED_SUBMITTED, FAILED
    event_details = Column(Text, default="{}")
    created_at = Column(DateTime, default=datetime.utcnow)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "job_id": self.job_id,
            "session_id": self.session_id,
            "command_id": self.command_id,
            "event_type": self.event_type,
            "event_details": json.loads(self.event_details) if self.event_details else {},
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class UserDecision(Base):
    __tablename__ = "user_decisions"

    job_id = Column(String(128), primary_key=True)
    decision = Column(String(32), nullable=False)  # APPLIED, DISMISSED, ARCHIVED, SAVED, NONE
    application_status = Column(String(64), default="NOT_APPLIED")
    title = Column(String(255), nullable=True)
    company = Column(String(255), nullable=True)
    portal = Column(String(64), nullable=True)
    job_url = Column(Text, nullable=True)
    source = Column(String(64), default="user_self_report")
    updated_at = Column(String(64), nullable=False)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "job_id": self.job_id,
            "decision": self.decision,
            "application_status": self.application_status,
            "receipt_verified": self.application_status in {"APPLIED_CONFIRMED", "CONFIRMED_SUBMITTED"},
            "title": self.title or self.job_id,
            "company": self.company or "",
            "portal": self.portal or "",
            "job_url": self.job_url or "",
            "source": self.source or "user_self_report",
            "updated_at": self.updated_at,
        }


class HROutreach(Base):
    __tablename__ = "hr_outreach"

    id = Column(Integer, primary_key=True, index=True)
    job_id = Column(String(128), index=True, nullable=True)
    company = Column(String(255), nullable=False)
    recruiter_name = Column(String(255), nullable=False)
    recruiter_title = Column(String(255), default="Technical Recruiter")
    recruiter_linkedin = Column(Text, nullable=True)
    email = Column(String(255), nullable=False)
    verification_score = Column(Float, default=0.0)    # 0-100%
    verification_status = Column(String(64), default="NEEDS_SOURCE")
    source_url = Column(Text, nullable=True)
    observed_at = Column(DateTime, nullable=True)
    source_quote = Column(Text, nullable=True)
    mx_found = Column(Boolean, default=False)
    email_subject = Column(String(255), nullable=False)
    email_body = Column(Text, nullable=False)
    status = Column(String(64), default="DRAFT")       # DRAFT, SENT, FAILED
    reason = Column(Text, nullable=True)
    sent_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "job_id": self.job_id,
            "company": self.company,
            "recruiter_name": self.recruiter_name,
            "recruiter_title": self.recruiter_title,
            "recruiter_linkedin": self.recruiter_linkedin or "",
            "email": self.email,
            "verification_score": round(self.verification_score or 0.0, 1),
            "verification_status": self.verification_status,
            "source_url": self.source_url,
            "observed_at": self.observed_at.isoformat() if self.observed_at else None,
            "source_quote": self.source_quote,
            "mx_found": self.mx_found,
            "email_subject": self.email_subject,
            "email_body": self.email_body,
            "reason": self.reason or "",
            "status": self.status,
            "sent_at": self.sent_at.isoformat() if self.sent_at else None,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class DOMLog(Base):
    __tablename__ = "dom_logs"

    id = Column(Integer, primary_key=True, index=True)
    job_id = Column(String(128), index=True, nullable=False)
    step_number = Column(Integer, default=1)
    step_name = Column(String(255), nullable=False)
    action_type = Column(String(64), nullable=False)  # fill, select, upload_resume, click, inspect, completed
    selector_or_agent_id = Column(String(128), nullable=True)
    input_value = Column(Text, nullable=True)
    distilled_snapshot = Column(Text, nullable=True) # JSON snapshot of distilled elements
    result_status = Column(String(64), default="success") # success, warning, error, paused
    notes = Column(Text, nullable=True)
    timestamp = Column(DateTime, default=datetime.utcnow)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "job_id": self.job_id,
            "step_number": self.step_number,
            "step_name": self.step_name,
            "action_type": self.action_type,
            "selector_or_agent_id": self.selector_or_agent_id or "",
            "input_value": self.input_value or "",
            "distilled_snapshot": json.loads(self.distilled_snapshot) if self.distilled_snapshot else {},
            "result_status": self.result_status,
            "notes": self.notes or "",
            "timestamp": self.timestamp.isoformat() if self.timestamp else None,
        }


class RunHistory(Base):
    __tablename__ = "run_history"

    id = Column(Integer, primary_key=True, index=True)
    run_type = Column(String(64), nullable=False) # DEMO_GENERATION, SCHEDULED_SCOUT, MANUAL_SCOUT, DOM_APPLY_BATCH
    jobs_discovered = Column(Integer, default=0)
    high_odds_matches = Column(Integer, default=0)
    applications_submitted = Column(Integer, default=0)
    hr_contacts_found = Column(Integer, default=0)
    emails_sent = Column(Integer, default=0)
    status = Column(String(64), default="COMPLETED")
    summary_markdown = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "run_type": self.run_type,
            "jobs_discovered": self.jobs_discovered,
            "high_odds_matches": self.high_odds_matches,
            "applications_submitted": self.applications_submitted,
            "hr_contacts_found": self.hr_contacts_found,
            "emails_sent": self.emails_sent,
            "status": self.status,
            "summary_markdown": self.summary_markdown or "",
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


def run_schema_migrations():
    """Applies additive schema migrations idempotently without resetting or deleting any data."""
    import sqlite3
    con = sqlite3.connect(DB_PATH, timeout=30)
    try:
        cur = con.cursor()
        cur.execute("BEGIN IMMEDIATE")
        existing_cols = {row[1] for row in cur.execute("PRAGMA table_info(jobs_ledger)").fetchall()}
        new_cols = [
            ("raw_snippet", "TEXT"),
            ("lead_only", "BOOLEAN DEFAULT 0"),
            ("description_source", "VARCHAR(64) DEFAULT 'snippet'"),
            ("description_fetched_at", "DATETIME"),
            ("posted_at", "DATETIME"),
            ("posted_at_precision", "VARCHAR(32) DEFAULT 'unknown'"),
            ("first_seen_at", "DATETIME"),
            ("last_seen_at", "DATETIME"),
            ("canonical_requisition_id", "VARCHAR(128)"),
            ("source_urls", "TEXT DEFAULT '[]'"),
            ("content_hash", "VARCHAR(64)"),
            ("extractor_version", "VARCHAR(32) DEFAULT 'v1'"),
            ("intake_status", "VARCHAR(64) DEFAULT 'DISCOVERED'"),
            ("eligibility_status", "VARCHAR(64) DEFAULT 'NEEDS_REVIEW'"),
            ("availability_status", "VARCHAR(64) DEFAULT 'UNKNOWN'"),
            ("decision_status", "VARCHAR(64) DEFAULT 'NONE'"),
            ("application_status", "VARCHAR(64) DEFAULT 'NOT_APPLIED'")
        ]
        for column in JobPosting.__table__.columns:
            if column.name not in existing_cols and not column.primary_key:
                if column.name not in {name for name, _ in new_cols}:
                    new_cols.append((column.name, str(column.type.compile(engine.dialect))))
        for col_name, col_type in new_cols:
            if col_name not in existing_cols:
                try:
                    cur.execute(f"ALTER TABLE jobs_ledger ADD COLUMN {col_name} {col_type}")
                except Exception as e_col:
                    print(f"[DB Migration Note]: Column {col_name} alter warning: {e_col}")
        from modules.vacancy_identity import source_identity
        cur.execute("CREATE INDEX IF NOT EXISTS ix_jobs_ledger_posting_identity ON jobs_ledger(posting_identity)")
        missing = cur.execute("SELECT id, job_url FROM jobs_ledger WHERE posting_identity IS NULL").fetchall()
        cur.executemany("UPDATE jobs_ledger SET posting_identity=? WHERE id=?",
                        ((source_identity(url) or '', row_id) for row_id, url in missing))
        session_cols = {row[1] for row in cur.execute("PRAGMA table_info(application_sessions)").fetchall()}
        for column in ApplicationSession.__table__.columns:
            if column.name not in session_cols and not column.primary_key:
                cur.execute(f"ALTER TABLE application_sessions ADD COLUMN {column.name} {column.type.compile(engine.dialect)}")
        cur.execute("CREATE UNIQUE INDEX IF NOT EXISTS ix_automatic_application_url ON application_sessions(automatic_url) WHERE automatic_url IS NOT NULL")
                # Add reason column to hr_outreach if not present
        hr_cols = {row[1] for row in cur.execute("PRAGMA table_info(hr_outreach)").fetchall()}
        for column in HROutreach.__table__.columns:
            if column.name not in hr_cols and not column.primary_key:
                cur.execute(f"ALTER TABLE hr_outreach ADD COLUMN {column.name} {column.type.compile(engine.dialect)}")
                hr_cols.add(column.name)
        if "reason" not in hr_cols:
            cur.execute("ALTER TABLE hr_outreach ADD COLUMN reason TEXT")
        cur.execute("""CREATE TABLE IF NOT EXISTS user_decisions (
            job_id VARCHAR(128) PRIMARY KEY,
            decision VARCHAR(32) NOT NULL,
            application_status VARCHAR(64) DEFAULT 'NOT_APPLIED',
            title VARCHAR(255),
            company VARCHAR(255),
            portal VARCHAR(64),
            job_url TEXT,
            source VARCHAR(64) DEFAULT 'user_self_report',
            updated_at VARCHAR(64) NOT NULL
        )""")
        con.commit()
    finally:
        con.close()


def init_db():
    Base.metadata.create_all(bind=engine)
    run_schema_migrations()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# Sticky statuses that must NEVER be overwritten backwards by rediscovery
from modules.vacancy_contract import STOP_STATUSES, USER_DECISION_STATUSES
STICKY_STATUSES = set(STOP_STATUSES) | {
    "APPROVED_BY_USER",
    "APPROVED",
    "QUEUED",
    "STAGED",
    "PAUSED_FOR_HUMAN_REVIEW",
    "NEEDS_INPUT",
    "NEEDS_LOGIN",
}


def upsert_job(job_data: Dict[str, Any]) -> JobPosting:
    from modules.vacancy_identity import source_identity
    job_data = dict(job_data)
    if 'job_url' in job_data:
        job_data['posting_identity'] = source_identity(job_data['job_url']) or ''
    for key in ('matched_skills', 'missing_skills', 'matching_projects', 'source_urls'):
        if key in job_data:
            job_data[key] = json.dumps(string_list(job_data[key], comma_separated=key != 'source_urls'))
    db = SessionLocal()
    try:
        db.connection().exec_driver_sql("BEGIN IMMEDIATE")
        job_id = job_data.get("job_id")
        existing = db.query(JobPosting).filter(JobPosting.job_id == job_id).first()
        if not existing and job_data.get('posting_identity'):
            existing = db.query(JobPosting).filter_by(posting_identity=job_data['posting_identity']).order_by(JobPosting.id).first()
            if existing:
                job_data['job_id'] = job_id = existing.job_id
        # Defense at the persistence boundary: legacy importers cannot assign
        # positive states without satisfying the same evidence contract.
        from modules.candidate import load_candidate_profile, profile_hash as compute_profile_hash
        from modules.opportunity_policy import assess_opportunity, POLICY_VERSION
        from modules.vacancy_contract import is_saved_employer_preview, readiness, utc_time, posting_fingerprint, policy_digest
        profile = load_candidate_profile()
        saved = existing.to_dict() if existing else {}
        combined = {**saved, **job_data}
        if (existing and all(combined.get(k) == saved.get(k) for k in ('job_url', 'company', 'title'))
                and is_saved_employer_preview(saved, job_data.get('description'))):
            for key in ('description', 'description_source', 'lead_only'):
                combined[key] = job_data[key] = saved[key]
        if existing and (len(str(job_data.get('description') or '')) < 200 or job_data.get('lead_only')):
            combined.update(description=existing.description, description_source=existing.description_source, lead_only=existing.lead_only)
        previous_evidence = json_object(existing.evidence if existing else {})
        incoming_evidence = dict(json_object(job_data.get('evidence')))
        # Some portal responses send an empty employer object when company
        # information is missing. Preserve existing evidence for the same employer.
        if existing and combined.get('company') == existing.company and not incoming_evidence.get('employer'):
            incoming_evidence.pop('employer', None)
        # A discovery adapter can carry a check read before this transaction.
        # An older result must not replace a later observation of the same URL.
        previous_check = json_object(previous_evidence.get('verification'))
        incoming_check = json_object(incoming_evidence.get('verification'))
        if previous_check.get('checked_url') == combined.get('job_url') and 'verification' in incoming_evidence:
            previous_at = utc_time(previous_check.get('checked_at'))
            incoming_at = utc_time(incoming_check.get('checked_at'))
            if previous_at and (not incoming_at or incoming_at < previous_at):
                incoming_evidence.pop('verification')
        combined['evidence'] = {**previous_evidence, **incoming_evidence}
        assessment = assess_opportunity(combined, profile)
        assessment['profile_hash'] = compute_profile_hash(profile)[:16]
        assessment['content_hash'] = posting_fingerprint(combined)
        assessment['policy_hash'] = policy_digest()
        assessment['matcher_version'] = POLICY_VERSION
        contract = readiness(combined, assessment)
        check = json_object(combined['evidence'].get('verification'))
        job_data.update(eligibility_status=assessment['status'], eligibility_reason=assessment['summary'],
                        matched_skills=assessment['matched_skills'], missing_skills=assessment['required_skill_gaps'],
                        availability_status=contract['availability_status'],
                        availability_checked_at=utc_time(check.get('checked_at')),
                        availability_expires_at=utc_time(check.get('expires_at')),
                        evidence={**combined['evidence'], 'assessment': assessment})
        if job_data.get('status') == 'READY_TO_APPLY' and not contract['shortlist_ready']:
            job_data['status'] = 'NEEDS_REVIEW'
        # Restore durable user decision if recorded separately
        saved_dec = db.query(UserDecision).filter(UserDecision.job_id == job_id).first() if job_id else None
        if saved_dec and saved_dec.decision in USER_DECISION_STATUSES:
            job_data['decision_status'] = saved_dec.decision
            if saved_dec.decision == 'APPLIED' and (not existing or existing.status not in STICKY_STATUSES):
                job_data['status'] = 'APPLIED'
            elif saved_dec.decision in {'DISMISSED', 'ARCHIVED', 'REJECTED', 'SKIPPED'}:
                job_data['status'] = saved_dec.decision
        matching_proj = job_data.get("matching_projects", [])
        if isinstance(matching_proj, list):
            matching_proj_str = json.dumps(matching_proj)
        else:
            matching_proj_str = str(matching_proj)

        ms = job_data.get("missing_skills", [])
        ms_str = json.dumps(ms) if isinstance(ms, list) else str(ms)
        crack = job_data.get("crackability", "CRACKABLE_WITH_PREP")
        gap = job_data.get("gap_analysis", "")

        if existing:
            incoming_status = job_data.get("status")
            incoming_desc = job_data.get("description", "")

            # If existing status or decision is sticky, preserve it
            if existing.status in STICKY_STATUSES or (existing.decision_status or 'NONE') in USER_DECISION_STATUSES:
                status_to_keep = existing.status
                job_data['decision_status'] = existing.decision_status
                if existing.application_status in {'APPLIED_CONFIRMED', 'CONFIRMED_SUBMITTED', 'SELF_REPORTED'}:
                    job_data['application_status'] = existing.application_status
            elif existing.status == "NEEDS_DETAILS" and incoming_status and len(incoming_desc) >= 200:
                # Upgrading from NEEDS_DETAILS with real description
                status_to_keep = incoming_status
            else:
                status_to_keep = incoming_status or existing.status

            incoming_is_stub = (job_data.get("lead_only") is True or len(str(incoming_desc or "").strip()) < 200)
            has_verified_description = not existing.lead_only and len(str(existing.description or "").strip()) >= 200
            for k, v in job_data.items():
                if k == "matching_projects":
                    existing.matching_projects = matching_proj_str
                elif k == "missing_skills":
                    existing.missing_skills = ms_str
                elif k == "status":
                    existing.status = status_to_keep
                elif k == "description":
                    # Never downgrade an existing full description with a stub or empty string
                    if not incoming_is_stub or not existing.description:
                        existing.description = v
                elif incoming_is_stub and has_verified_description and k in {"lead_only", "description_source", "content_hash", "description_fetched_at", "intake_status"}:
                    continue
                elif k in {"evidence", "matched_skills", "score_explanation"}:
                    setattr(existing, k, json.dumps(v) if isinstance(v, (dict, list)) else v)
                elif hasattr(existing, k) and k not in ("id", "created_at"):
                    setattr(existing, k, v)

            # Append source_urls if new
            incoming_url = job_data.get("job_url")
            if incoming_url:
                try:
                    cur_urls = json.loads(existing.source_urls) if (existing.source_urls and existing.source_urls.startswith("[")) else [existing.job_url]
                    if incoming_url not in cur_urls:
                        cur_urls.append(incoming_url)
                        existing.source_urls = json.dumps(cur_urls)
                except Exception:
                    pass

            existing.last_seen_at = datetime.utcnow()
            existing.updated_at = datetime.utcnow()
            db.commit()
            db.refresh(existing)
            return existing
        else:
            s_url = job_data.get("job_url", "")
            job = JobPosting(
                job_id=job_data.get("job_id", ""),
                title=job_data.get("title", "Untitled"),
                company=job_data.get("company", "Company"),
                location=job_data.get("location", "Location Not Specified"),
                job_url=s_url,
                posting_identity=job_data.get('posting_identity'),
                portal=job_data.get("portal", "LinkedIn"),
                description=job_data.get("description", ""),
                date_posted=job_data.get("date_posted", "Date Unknown"),
                selection_score=job_data.get("selection_score", 0.0),
                freshness_score=job_data.get("freshness_score", 0.0),
                experience_fit_score=job_data.get("experience_fit_score", 0.0),
                stack_overlap_score=job_data.get("stack_overlap_score", 0.0),
                friction_score=job_data.get("friction_score", 0.0),
                matching_projects=matching_proj_str,
                tailored_pitch=job_data.get("tailored_pitch", ""),
                missing_skills=ms_str,
                crackability=crack,
                gap_analysis=gap,
                status=job_data.get("status", "DISCOVERED"),
                application_steps_completed=job_data.get("application_steps_completed", 0),
                raw_snippet=job_data.get("raw_snippet"),
                lead_only=job_data.get("lead_only", False),
                description_source=job_data.get("description_source", "snippet"),
                canonical_requisition_id=job_data.get("canonical_requisition_id"),
                source_urls=json.dumps([s_url]) if s_url else "[]",
                content_hash=job_data.get("content_hash"),
                extractor_version=job_data.get("extractor_version", "v1"),
                intake_status=job_data.get("intake_status", "DISCOVERED"),
                eligibility_status=job_data.get("eligibility_status", "NEEDS_REVIEW"),
                availability_status=job_data.get("availability_status", "UNKNOWN"),
                decision_status=job_data.get("decision_status", "NONE"),
                application_status=job_data.get("application_status", "NOT_APPLIED"),
            )
            extra_fields = {"country", "region", "remote_type", "remote_scope_text", "visa_sponsorship", "visa_evidence",
                            "relocation_support", "work_auth_required_text", "salary_min", "salary_max", "salary_currency", "salary_period", "track",
                            "experience_range_raw", "evidence", "matched_skills", "score_explanation", "eligibility_reason", "profile_hash",
                            "availability_checked_at", "availability_expires_at", "description_fetched_at", "posted_at", "posted_at_precision"}
            for key in extra_fields & job_data.keys():
                value = job_data[key]
                setattr(job, key, json.dumps(value) if isinstance(value, (dict, list)) else value)
            db.add(job)
            db.commit()
            db.refresh(job)
            return job
    finally:
        db.close()


def get_all_jobs(status: Optional[str] = None, limit: int = 200) -> List[Dict[str, Any]]:
    db = SessionLocal()
    try:
        query = db.query(JobPosting)
        if status:
            query = query.filter(JobPosting.status == status)
        query = query.order_by(JobPosting.selection_score.desc(), JobPosting.created_at.desc())
        jobs = query.limit(limit).all()
        return [j.to_dict() for j in jobs]
    finally:
        db.close()


def get_job_by_id(job_id: str) -> Optional[Dict[str, Any]]:
    db = SessionLocal()
    try:
        job = db.query(JobPosting).filter(JobPosting.job_id == job_id).first()
        return job.to_dict() if job else None
    finally:
        db.close()


def delete_job_by_id(job_id: str) -> bool:
    db = SessionLocal()
    try:
        job = db.query(JobPosting).filter(JobPosting.job_id == job_id).first()
        if job:
            db.delete(job)
            db.commit()
            return True
        return False
    finally:
        db.close()


def update_job_status(job_id: str, status: str, application_steps: Optional[int] = None, application_status: Optional[str] = None) -> Optional[Dict[str, Any]]:
    db = SessionLocal()
    try:
        job = db.query(JobPosting).filter(JobPosting.job_id == job_id).first()
        if job:
            job.status = status
            if status in ('APPLIED', 'APPLIED_CONFIRMED'):
                # Keep self-reported applications distinct from employer-observed receipts
                if job.application_status not in ('APPLIED_CONFIRMED', 'CONFIRMED_SUBMITTED'):
                    job.application_status = application_status or ('APPLIED_CONFIRMED' if status == 'APPLIED_CONFIRMED' else 'SELF_REPORTED')
                job.decision_status = 'APPLIED'
            elif status in ('ARCHIVED', 'DISMISSED', 'REJECTED', 'SKIPPED'):
                job.decision_status = status
                if application_status is not None:
                    job.application_status = application_status
            elif application_status is not None:
                job.application_status = application_status
            if application_steps is not None:
                job.application_steps_completed = application_steps
            job.updated_at = datetime.utcnow()
            db.commit()
            db.refresh(job)
            return job.to_dict()
        return None
    finally:
        db.close()


def record_user_decision(
    job_id: str,
    decision: str,
    *,
    title: Optional[str] = None,
    company: Optional[str] = None,
    portal: Optional[str] = None,
    job_url: Optional[str] = None,
    updated_at: Optional[str] = None,
    source: str = "user_self_report",
) -> Optional[Dict[str, Any]]:
    from datetime import timezone as _tz
    from modules.vacancy_contract import readiness
    dec = str(decision or "NONE").upper()
    if dec not in {"APPLIED", "DISMISSED", "ARCHIVED", "REJECTED", "SKIPPED", "NONE"}:
        raise ValueError(f"Unsupported user decision: {decision}")
    ts = updated_at or datetime.now(_tz.utc).isoformat()
    db = SessionLocal()
    try:
        job = db.query(JobPosting).filter(JobPosting.job_id == job_id).first()
        if not job and dec == "NONE":
            row = db.query(UserDecision).filter(UserDecision.job_id == job_id).first()
            if row:
                db.delete(row)
                db.commit()
            return {"job_id": job_id, "decision": "NONE", "updated_at": ts}
        if job:
            title = title or job.title
            company = company or job.company
            portal = portal or job.portal
            job_url = job_url or job.job_url
            has_receipt = job.application_status in {"APPLIED_CONFIRMED", "CONFIRMED_SUBMITTED"} or job.status == "APPLIED_SUCCESSFULLY"
            if dec == "APPLIED":
                job.decision_status = "APPLIED"
                if not has_receipt:
                    job.status = "APPLIED"
                    job.application_status = "SELF_REPORTED"
            elif dec in {"DISMISSED", "ARCHIVED", "REJECTED", "SKIPPED"}:
                job.decision_status = dec
                if not has_receipt:
                    job.status = dec
            else:
                from modules.candidate import load_candidate_profile
                from modules.opportunity_policy import assess_opportunity
                job.decision_status = "NONE"
                if not has_receipt:
                    job.application_status = "NOT_APPLIED"
                    job.status = "DISCOVERED"
                    job_dict = job.to_dict()
                    assessment = assess_opportunity(job_dict, load_candidate_profile())
                    contract = readiness(job_dict, assessment)
                    job.status = (
                        "ARCHIVED_CLOSED"
                        if contract["availability_status"] == "CLOSED"
                        else "READY_TO_APPLY"
                        if contract["shortlist_ready"]
                        else "NEEDS_REVIEW"
                        if assessment["status"] != "INELIGIBLE"
                        else "SKIPPED_LOW_ODDS"
                    )
            job.updated_at = datetime.utcnow()

        row = db.query(UserDecision).filter(UserDecision.job_id == job_id).first()
        app_state = (
            job.application_status if job else ("SELF_REPORTED" if dec == "APPLIED" else "NOT_APPLIED")
        )
        if dec == "NONE":
            if row:
                db.delete(row)
            db.commit()
            return {
                "job_id": job_id,
                "decision": "NONE",
                "application_status": app_state,
                "receipt_verified": app_state in {"APPLIED_CONFIRMED", "CONFIRMED_SUBMITTED"},
                "restored_status": job.status if job else "NEEDS_REVIEW",
                "updated_at": ts,
            }
        if not row:
            row = UserDecision(
                job_id=job_id,
                decision=dec,
                application_status=app_state,
                title=title,
                company=company,
                portal=portal,
                job_url=job_url,
                source=source,
                updated_at=ts,
            )
            db.add(row)
        else:
            row.decision = dec
            row.application_status = app_state
            if title:
                row.title = title
            if company:
                row.company = company
            if portal:
                row.portal = portal
            if job_url:
                row.job_url = job_url
            row.source = source
            row.updated_at = ts
        db.commit()
        db.refresh(row)
        return row.to_dict()
    finally:
        db.close()


def get_user_decisions_list() -> List[Dict[str, Any]]:
    db = SessionLocal()
    try:
        rows = db.query(UserDecision).order_by(UserDecision.updated_at.desc()).all()
        by_id = {r.job_id: r.to_dict() for r in rows}
        legacy_rows = db.query(JobPosting).filter(
            (JobPosting.status.in_(["APPLIED", "APPLIED_SUCCESSFULLY", "APPLIED_CONFIRMED", "CONFIRMED_SUBMITTED", "ARCHIVED", "DISMISSED", "REJECTED", "REJECTED_BY_USER"]))
            | (JobPosting.decision_status.in_(["APPLIED", "DISMISSED", "ARCHIVED", "REJECTED", "SKIPPED"]))
            | (JobPosting.application_status.in_(["APPLIED_CONFIRMED", "CONFIRMED_SUBMITTED", "SELF_REPORTED"]))
        ).order_by(JobPosting.updated_at.desc()).all()
        for r in legacy_rows:
            if r.job_id in by_id:
                continue
            has_receipt = r.application_status in {"APPLIED_CONFIRMED", "CONFIRMED_SUBMITTED"} or r.status == "APPLIED_SUCCESSFULLY"
            is_applied = has_receipt or r.status == "APPLIED" or r.decision_status == "APPLIED"
            dec = "APPLIED" if is_applied else (r.decision_status if r.decision_status in USER_DECISION_STATUSES else "DISMISSED")
            by_id[r.job_id] = {
                "job_id": r.job_id,
                "decision": dec,
                "application_status": r.application_status or ("SELF_REPORTED" if is_applied else "NOT_APPLIED"),
                "receipt_verified": has_receipt,
                "title": r.title,
                "company": r.company,
                "portal": r.portal,
                "job_url": r.job_url,
                "source": "employer_receipt" if has_receipt else "user_self_report",
                "updated_at": r.updated_at.isoformat() if r.updated_at else None,
            }
        return sorted(by_id.values(), key=lambda x: str(x.get("updated_at") or ""), reverse=True)
    finally:
        db.close()


def create_hr_outreach(outreach_data: Dict[str, Any]) -> HROutreach:
    from modules.vacancy_contract import utc_time
    from modules.web_safety import public_job_url
    sourced = bool(public_job_url(outreach_data.get('source_url','')) and utc_time(outreach_data.get('observed_at')) and outreach_data.get('source_quote'))
    db = SessionLocal()
    try:
        rec = HROutreach(
            job_id=outreach_data.get("job_id"),
            company=outreach_data["company"],
            recruiter_name=outreach_data["recruiter_name"],
            recruiter_title=outreach_data.get("recruiter_title", "Technical Recruiter"),
            recruiter_linkedin=outreach_data.get("recruiter_linkedin"),
            email=outreach_data["email"],
            verification_score=outreach_data.get("verification_score", 0.0),
            verification_status="PUBLIC_SOURCE" if sourced else "NEEDS_SOURCE",
            source_url=outreach_data.get('source_url'),
            observed_at=utc_time(outreach_data.get('observed_at')),
            source_quote=outreach_data.get('source_quote'),
            mx_found=bool(outreach_data.get("mx_found", False)),
            email_subject=outreach_data["email_subject"],
            email_body=outreach_data["email_body"],
            reason=outreach_data.get("reason", ""),
            status=outreach_data.get("status", "DRAFT"),
        )
        db.add(rec)
        db.commit()
        db.refresh(rec)
        return rec
    finally:
        db.close()


def get_all_hr_outreach(limit: int = 200) -> List[Dict[str, Any]]:
    db = SessionLocal()
    try:
        records = db.query(HROutreach).order_by(HROutreach.created_at.desc()).limit(limit).all()
        return [r.to_dict() for r in records]
    finally:
        db.close()


def update_hr_outreach_status(outreach_id: int, status: str) -> Optional[Dict[str, Any]]:
    db = SessionLocal()
    try:
        rec = db.query(HROutreach).filter(HROutreach.id == outreach_id).first()
        if rec:
            rec.status = status
            if status == "SENT":
                rec.sent_at = datetime.utcnow()
            db.commit()
            db.refresh(rec)
            return rec.to_dict()
        return None
    finally:
        db.close()


def add_dom_log(
    job_id: str,
    step_number: int,
    step_name: str,
    action_type: str,
    selector_or_agent_id: Optional[str] = None,
    input_value: Optional[str] = None,
    distilled_snapshot: Optional[Any] = None,
    result_status: str = "success",
    notes: Optional[str] = None
) -> DOMLog:
    db = SessionLocal()
    try:
        snapshot_str = json.dumps(distilled_snapshot) if distilled_snapshot else "{}"
        log = DOMLog(
            job_id=job_id,
            step_number=step_number,
            step_name=step_name,
            action_type=action_type,
            selector_or_agent_id=selector_or_agent_id,
            input_value=input_value,
            distilled_snapshot=snapshot_str,
            result_status=result_status,
            notes=notes,
        )
        db.add(log)
        db.commit()
        db.refresh(log)
        return log
    finally:
        db.close()


def get_dom_logs_for_job(job_id: str) -> List[Dict[str, Any]]:
    db = SessionLocal()
    try:
        logs = db.query(DOMLog).filter(DOMLog.job_id == job_id).order_by(DOMLog.step_number.asc()).all()
        return [l.to_dict() for l in logs]
    finally:
        db.close()


def record_run_history(run_data: Dict[str, Any]) -> RunHistory:
    db = SessionLocal()
    try:
        rec = RunHistory(
            run_type=run_data.get("run_type", "MANUAL_SCOUT"),
            jobs_discovered=run_data.get("jobs_discovered", 0),
            high_odds_matches=run_data.get("high_odds_matches", 0),
            applications_submitted=run_data.get("applications_submitted", 0),
            hr_contacts_found=run_data.get("hr_contacts_found", 0),
            emails_sent=run_data.get("emails_sent", 0),
            status=run_data.get("status", "COMPLETED"),
            summary_markdown=run_data.get("summary_markdown", ""),
        )
        db.add(rec)
        db.commit()
        db.refresh(rec)
        return rec
    finally:
        db.close()


def get_pipeline_stats() -> Dict[str, Any]:
    db = SessionLocal()
    try:
        total_jobs = db.query(JobPosting).count()
        high_probability_jobs = db.query(JobPosting).filter(JobPosting.selection_score >= 78.0).count()
        applications_submitted = db.query(JobPosting).filter(JobPosting.status == "APPLIED_SUCCESSFULLY").count()
        paused_for_review = db.query(JobPosting).filter(JobPosting.status == "PAUSED_FOR_HUMAN_REVIEW").count()
        ready_to_apply = db.query(JobPosting).filter(JobPosting.status == "READY_TO_APPLY").count()
        needs_details = db.query(JobPosting).filter(JobPosting.status == "NEEDS_DETAILS").count()

        hr_total = db.query(HROutreach).count()
        hr_emails_sent = db.query(HROutreach).filter(HROutreach.status == "SENT").count()
        hr_verified = db.query(HROutreach).filter(HROutreach.verification_score >= 80.0).count()

        # Score distributions
        score_bins = {
            "90-100": db.query(JobPosting).filter(JobPosting.selection_score >= 90.0).count(),
            "78-89": db.query(JobPosting).filter(JobPosting.selection_score >= 78.0, JobPosting.selection_score < 90.0).count(),
            "60-77": db.query(JobPosting).filter(JobPosting.selection_score >= 60.0, JobPosting.selection_score < 78.0).count(),
            "<60": db.query(JobPosting).filter(JobPosting.selection_score < 60.0).count(),
        }

        # Portal breakdowns
        from sqlalchemy import func
        portal_counts = db.query(JobPosting.portal, func.count(JobPosting.id)).group_by(JobPosting.portal).all()
        portals = {p: c for p, c in portal_counts if p}
        for default_p in ["AICTE / Govt", "LinkedIn", "Naukri", "Indeed", "Foundit", "Web Signal"]:
            if default_p not in portals:
                portals[default_p] = 0

        return {
            "total_jobs": total_jobs,
            "high_probability_jobs": high_probability_jobs,
            "applications_submitted": applications_submitted,
            "paused_for_review": paused_for_review,
            "ready_to_apply": ready_to_apply,
            "needs_details": needs_details,
            "hr_total": hr_total,
            "hr_emails_sent": hr_emails_sent,
            "hr_verified": hr_verified,
            "score_bins": score_bins,
            "portal_distribution": portals,
            "updated_at": datetime.utcnow().isoformat()
        }
    finally:
        db.close()


def clear_all_data():
    db = SessionLocal()
    try:
        db.query(DOMLog).delete()
        db.query(HROutreach).delete()
        db.query(JobPosting).delete()
        db.query(RunHistory).delete()
        db.commit()
    finally:
        db.close()


def enqueue_application_session(job_id: str, approval: Optional[Dict[str, Any]] = None, *,
                                automatic_url=None, worker_id=None, prefill_url=None) -> Dict[str, Any]:
    import uuid
    db = SessionLocal()
    try:
        db.connection().exec_driver_sql("BEGIN IMMEDIATE")
        j = db.query(JobPosting).filter(JobPosting.job_id == job_id).first()
        if not j:
            raise ValueError("Job not found.")
        if j.application_status == "APPLIED_CONFIRMED" or j.status == "APPLIED_SUCCESSFULLY":
            raise ValueError("This application has already been submitted.")
        history = db.query(ApplicationSession).filter_by(job_id=job_id)
        if history.filter(ApplicationSession.submit_started_at.isnot(None)).first():
            raise ValueError("A submission was already attempted. Check the employer receipt.")
        if prefill_url:
            from modules.vacancy_contract import requested_form_url
            if automatic_url or requested_form_url(j.to_dict()) != prefill_url:
                raise ValueError('The application form changed. Check the posting again.')
            prior = db.query(ApplicationSession).filter(
                (ApplicationSession.automatic_url == prefill_url) | (ApplicationSession.approved_url == prefill_url)
            ).filter(ApplicationSession.status != 'CANCELLED').all()
            if any(s.submit_started_at or s.status == 'CONFIRMED_SUBMITTED' for s in prior):
                raise ValueError('An application was already attempted on this employer form.')
            if any(s.job_id != job_id for s in prior):
                raise ValueError('This form already has a session under another posting. Open Applications.')
        if automatic_url:
            from modules.lever_application import target_form
            if not worker_id or target_form(j.to_dict()) != automatic_url:
                raise ValueError("The verified Lever application route has changed.")
            if history.first() or db.query(ApplicationSession).filter_by(automatic_url=automatic_url).first():
                raise ValueError("This vacancy already has an application session.")
        # Check if already queued or active
        existing = db.query(ApplicationSession).filter(
            ApplicationSession.job_id == job_id,
            ApplicationSession.status.in_(["QUEUED", "CLAIMED", "IN_PROGRESS", "AUTO_FILLING", "PREFILLING", "STAGED", "NEEDS_INPUT", "NEEDS_LOGIN", "NEEDS_REAPPROVAL"])
        ).first()
        if existing and not (prefill_url and existing.approved_by == 'candidate_prefill'):
            return existing.to_dict()

        from modules.vacancy_contract import readiness
        contract = readiness(j.to_dict())
        if not prefill_url and not contract['shortlist_ready']:
            raise ValueError('Application cannot be queued: ' + '; '.join(contract['review_reasons']))

        sess_id = f"sess_{int(datetime.utcnow().timestamp())}_{uuid.uuid4().hex[:6]}"
        sess = existing or ApplicationSession(
            session_id=sess_id,
            job_id=job_id,
            status="QUEUED",
            event_log=json.dumps([{"event": "ENQUEUED", "timestamp": datetime.utcnow().isoformat()}])
        )
        from modules.application_approval import approval_snapshot
        for key, value in approval_snapshot(j.to_dict()).items():
            if key in {"approved_profile_hash", "approved_content_hash", "approved_resume_sha256", "approved_url", "approved_by"}:
                setattr(sess, key, value)
        if prefill_url:
            sess.approved_by = 'candidate_prefill'
            sess.approved_url = prefill_url
            sess.status = 'PREFILLING'
            sess.worker_id = worker_id
            sess.control_action = None
        if automatic_url:
            from datetime import timedelta
            sess.status = 'AUTO_FILLING'
            sess.approved_by = 'local_auto_apply'
            sess.automatic_url = automatic_url
            sess.worker_id = worker_id
            sess.worker_heartbeat_at = datetime.utcnow()
            sess.lease_expires_at = sess.worker_heartbeat_at + timedelta(minutes=5)
        db.add(sess)
        
        # Also ensure job is marked APPROVED_BY_USER
        j = db.query(JobPosting).filter(JobPosting.job_id == job_id).first()
        if j:
            j.status = "APPROVED_BY_USER"
            j.decision_status = "APPROVED"
            j.application_status = sess.status
            
        db.commit()
        db.refresh(sess)
        return sess.to_dict()
    finally:
        db.close()


def claim_next_application_session(worker_id: str, lease_seconds: int = 300, job_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
    from datetime import timedelta
    db = SessionLocal()
    try:
        db.connection().exec_driver_sql("BEGIN IMMEDIATE")
        now = datetime.utcnow()
        # Find next QUEUED session or expired lease
        query = db.query(ApplicationSession).filter(
            (ApplicationSession.status == "QUEUED") |
            ((ApplicationSession.status.in_(["CLAIMED", "IN_PROGRESS"])) & (ApplicationSession.lease_expires_at < now))
        )
        if job_id:
            query = query.filter(ApplicationSession.job_id == job_id)
        sess = query.order_by(ApplicationSession.created_at.asc()).first()

        if not sess:
            return None
        job = db.query(JobPosting).filter(JobPosting.job_id == sess.job_id).first()
        if not job or job.decision_status in {"REJECTED", "ARCHIVED"} or job.status in {"REJECTED_BY_USER", "APPLIED_SUCCESSFULLY"}:
            sess.status = "CANCELLED"
            db.commit()
            return None

        from modules.application_approval import approval_matches
        from modules.vacancy_contract import readiness
        if not approval_matches(sess.to_dict(), job.to_dict()) or not readiness(job.to_dict())['shortlist_ready']:
            sess.status = 'NEEDS_REAPPROVAL'
            db.commit()
            return None
        # One browser session per PC. Paused tasks retain ownership while alive.
        active = db.query(ApplicationSession).filter(
            ApplicationSession.session_id != sess.session_id,
            ApplicationSession.worker_id == worker_id,
            ApplicationSession.status.in_(['CLAIMED','IN_PROGRESS','STAGED','NEEDS_INPUT','NEEDS_LOGIN']),
            ApplicationSession.lease_expires_at > now).first()
        if active:
            return None

        sess.status = "CLAIMED"
        sess.worker_id = worker_id
        sess.worker_heartbeat_at = now
        sess.lease_expires_at = now + timedelta(seconds=lease_seconds)

        ev_list = json.loads(sess.event_log) if sess.event_log else []
        ev_list.append({"event": "CLAIMED", "worker_id": worker_id, "timestamp": now.isoformat()})
        sess.event_log = json.dumps(ev_list)

        db.commit()
        db.refresh(sess)
        return sess.to_dict()
    finally:
        db.close()


def update_application_session_status(session_id: str, status: str, event_data: Optional[Dict[str, Any]] = None, worker_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
    db = SessionLocal()
    try:
        db.connection().exec_driver_sql('BEGIN IMMEDIATE')
        sess = db.query(ApplicationSession).filter(ApplicationSession.session_id == session_id).first()
        if not sess:
            return None
        if sess.status in {"CONFIRMED_SUBMITTED", "CANCELLED"} and status != sess.status:
            return sess.to_dict()
        if worker_id and (sess.worker_id != worker_id or not sess.lease_expires_at or sess.lease_expires_at < datetime.utcnow()):
            raise ValueError('This worker no longer owns the application lease.')
        if status == "CONFIRMED_SUBMITTED" and not (event_data and event_data.get('confirmation_source') == 'employer_page'
                and event_data.get('receipt_url') and (event_data.get("receipt_id") or event_data.get("receipt_text"))):
            raise ValueError("Employer confirmation evidence is required before marking an application submitted.")

        if sess.status == status:
            return sess.to_dict()
        sess.status = status
        now = datetime.utcnow()
        sess.worker_heartbeat_at = now

        ev_list = json.loads(sess.event_log) if sess.event_log else []
        ev_item = {"event": status, "timestamp": now.isoformat()}
        if event_data:
            ev_item["details"] = event_data
        ev_list.append(ev_item)
        sess.event_log = json.dumps(ev_list)

        # Update job table status accordingly
        j = db.query(JobPosting).filter(JobPosting.job_id == sess.job_id).first()
        if j and sess.approved_by == 'candidate_prefill':
            from modules.vacancy_contract import is_user_stopped
            if is_user_stopped(j.to_dict()):
                j = None
        if j:
            if status == "CONFIRMED_SUBMITTED":
                j.status = "APPLIED_SUCCESSFULLY"
                j.application_status = "APPLIED_CONFIRMED"
            elif status in {"STAGED", "NEEDS_INPUT", "NEEDS_LOGIN", "NEEDS_REAPPROVAL", "SUBMISSION_UNCONFIRMED"}:
                j.status = "PAUSED_FOR_HUMAN_REVIEW"
                j.application_status = status
            elif status == "FAILED":
                j.application_status = "FAILED"

        db.commit()
        db.refresh(sess)
        return sess.to_dict()
    finally:
        db.close()


def get_queued_application_sessions() -> List[Dict[str, Any]]:
    db = SessionLocal()
    try:
        sessions = db.query(ApplicationSession).filter(
            ApplicationSession.status.in_(["QUEUED", "CLAIMED", "IN_PROGRESS", "STAGED", "NEEDS_INPUT", "NEEDS_LOGIN", "NEEDS_REAPPROVAL"])
        ).order_by(ApplicationSession.created_at.asc()).all()
        return [s.to_dict() for s in sessions]
    finally:
        db.close()


def heartbeat_application_session(session_id: str, worker_id: str, lease_seconds: int = 300):
    from datetime import timedelta
    with SessionLocal() as db:
        db.query(ApplicationSession).filter(ApplicationSession.session_id == session_id,
            ApplicationSession.worker_id == worker_id,
            ApplicationSession.lease_expires_at >= datetime.utcnow(),
            ApplicationSession.status.in_(["CLAIMED", "IN_PROGRESS", "STAGED", "NEEDS_INPUT", "NEEDS_LOGIN"])).update({
                "worker_heartbeat_at": datetime.utcnow(), "lease_expires_at": datetime.utcnow() + timedelta(seconds=lease_seconds)
            }, synchronize_session=False)
        db.commit()


def cancel_application_session(session_id: str) -> Dict[str, Any]:
    with SessionLocal() as db:
        sess = db.query(ApplicationSession).filter(ApplicationSession.session_id == session_id).first()
        if not sess:
            raise ValueError("Session not found.")
        if sess.status == "CONFIRMED_SUBMITTED" or sess.submit_started_at:
            raise ValueError("A submission was attempted. Check the employer receipt before updating your records.")
        job = db.query(JobPosting).filter(JobPosting.job_id == sess.job_id).first()
        if job:
            job.decision_status = "NONE"
            job.status = "NEEDS_REVIEW"
            job.application_status = "CANCELLED"
        sess.status = "CANCELLED"
        events = json.loads(sess.event_log or "[]")
        events.append({"event": "CANCELLED", "timestamp": datetime.utcnow().isoformat()})
        sess.event_log = json.dumps(events)
        db.commit()
        return sess.to_dict()
