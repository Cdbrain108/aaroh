"""SQLite DDL schema for the Aaroh ledger."""
from __future__ import annotations

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS profiles (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    payload_json TEXT NOT NULL,
    profile_version TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS counters (
    name TEXT PRIMARY KEY,
    value INTEGER NOT NULL
);
INSERT OR IGNORE INTO counters (name, value) VALUES ('scan_seq', 0);

CREATE TABLE IF NOT EXISTS companies (
    company_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    domain TEXT NOT NULL UNIQUE,
    domain_aliases_json TEXT NOT NULL DEFAULT '[]',
    careers_url TEXT NOT NULL DEFAULT '',
    city_tags_json TEXT NOT NULL DEFAULT '[]',
    origin TEXT NOT NULL DEFAULT 'seed',
    source_url TEXT NOT NULL DEFAULT '',
    board_keys_json TEXT NOT NULL DEFAULT '[]',
    verified_at TEXT,
    status TEXT NOT NULL DEFAULT 'lead',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sources (
    source_id TEXT PRIMARY KEY,
    company_id TEXT NOT NULL DEFAULT '',
    provider TEXT NOT NULL,
    board_slug TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL DEFAULT 'ats',
    etag TEXT,
    last_modified TEXT,
    last_checked_at TEXT,
    last_success_at TEXT,
    next_due_at TEXT,
    failure_count INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    last_scan_seq INTEGER NOT NULL DEFAULT 0,
    snapshot_completeness TEXT NOT NULL DEFAULT 'unknown',
    last_item_count INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS jobs (
    job_id TEXT PRIMARY KEY,
    source_id TEXT NOT NULL,
    company_id TEXT NOT NULL,
    company TEXT NOT NULL,
    company_domain TEXT NOT NULL DEFAULT '',
    requisition_id TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL,
    location TEXT NOT NULL DEFAULT '',
    work_mode TEXT NOT NULL DEFAULT 'unknown',
    remote_scope TEXT NOT NULL DEFAULT 'unknown',
    description TEXT NOT NULL DEFAULT '',
    official_apply_url TEXT NOT NULL,
    source_url TEXT NOT NULL DEFAULT '',
    posted_at TEXT,
    posted_at_precision TEXT NOT NULL DEFAULT 'unknown',
    first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    last_checked_at TEXT NOT NULL,
    last_success_at TEXT,
    listing_verification TEXT NOT NULL DEFAULT 'verified_open',
    apply_url_verification TEXT NOT NULL DEFAULT 'verified_official',
    snapshot_completeness TEXT NOT NULL DEFAULT 'complete',
    content_hash TEXT NOT NULL,
    pay_min REAL,
    pay_max REAL,
    pay_currency TEXT,
    pay_period TEXT,
    experience_min_years REAL,
    experience_max_years REAL,
    experience_raw TEXT NOT NULL DEFAULT '',
    quotes_json TEXT NOT NULL DEFAULT '[]',
    active INTEGER NOT NULL DEFAULT 1,
    imported INTEGER NOT NULL DEFAULT 0,
    is_synthetic INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_jobs_source ON jobs (source_id, active);
CREATE INDEX IF NOT EXISTS idx_jobs_company ON jobs (company_id, active);

CREATE TABLE IF NOT EXISTS source_snapshots (
    snapshot_id TEXT PRIMARY KEY,
    source_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    scan_seq INTEGER NOT NULL,
    checked_at TEXT NOT NULL,
    etag TEXT,
    last_modified TEXT,
    completeness TEXT NOT NULL,
    outcome TEXT NOT NULL,
    item_count INTEGER NOT NULL DEFAULT 0,
    error TEXT
);

CREATE TABLE IF NOT EXISTS job_observations (
    observation_id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    source_id TEXT NOT NULL,
    source_type TEXT NOT NULL,
    source_url TEXT NOT NULL,
    official_apply_url TEXT NOT NULL,
    checked_at TEXT NOT NULL,
    snapshot_completeness TEXT NOT NULL,
    posted_at TEXT,
    posted_at_precision TEXT NOT NULL DEFAULT 'unknown',
    quotes_json TEXT NOT NULL DEFAULT '[]'
);
CREATE INDEX IF NOT EXISTS idx_obs_job ON job_observations (job_id, checked_at DESC);

CREATE TABLE IF NOT EXISTS job_aliases (
    alias_key TEXT PRIMARY KEY,
    canonical_job_id TEXT NOT NULL,
    source_id TEXT NOT NULL,
    source_url TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'confirmed',
    similarity_reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS matches (
    job_id TEXT PRIMARY KEY,
    content_hash TEXT NOT NULL,
    profile_version TEXT NOT NULL,
    policy_version TEXT NOT NULL,
    matcher_version TEXT NOT NULL,
    eligibility TEXT NOT NULL,
    score INTEGER NOT NULL,
    known_evidence_coverage REAL NOT NULL,
    breakdown_json TEXT NOT NULL,
    computed_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tracker_state (
    job_id TEXT PRIMARY KEY,
    status TEXT NOT NULL DEFAULT 'new',
    note TEXT NOT NULL DEFAULT '',
    recorded_by TEXT NOT NULL DEFAULT 'Candidate',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tracker_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id TEXT NOT NULL,
    status TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    recorded_by TEXT NOT NULL DEFAULT 'Candidate',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tracker_events_job ON tracker_events (job_id, event_id DESC);

CREATE TABLE IF NOT EXISTS contacts (
    contact_id TEXT PRIMARY KEY,
    company_id TEXT NOT NULL,
    job_id TEXT,
    channel_type TEXT NOT NULL,
    channel_value TEXT NOT NULL,
    provenance TEXT NOT NULL,
    source_url TEXT NOT NULL,
    checked_at TEXT NOT NULL,
    expires_at TEXT,
    status TEXT NOT NULL DEFAULT 'verified'
);
CREATE INDEX IF NOT EXISTS idx_contacts_company ON contacts (company_id);

CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    idempotency_key TEXT UNIQUE,
    mode TEXT NOT NULL,
    status TEXT NOT NULL,
    spec_json TEXT NOT NULL,
    summary_json TEXT NOT NULL DEFAULT '{}',
    worker_id TEXT,
    lease_expires_at TEXT,
    heartbeat_at TEXT,
    cancel_requested INTEGER NOT NULL DEFAULT 0,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    next_due_at TEXT,
    error TEXT
);

CREATE TABLE IF NOT EXISTS run_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    stage TEXT NOT NULL,
    event_type TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_run_events_run ON run_events (run_id, event_id);

CREATE TABLE IF NOT EXISTS quota_counters (
    quota_key TEXT NOT NULL,
    period_key TEXT NOT NULL,
    used_units INTEGER NOT NULL DEFAULT 0,
    budget_units INTEGER NOT NULL DEFAULT 0,
    used_usd REAL NOT NULL DEFAULT 0.0,
    budget_usd REAL NOT NULL DEFAULT 0.0,
    cooldown_until TEXT,
    disabled_reason TEXT,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (quota_key, period_key)
);

CREATE TABLE IF NOT EXISTS telemetry_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL,
    provider TEXT NOT NULL,
    tool_or_route TEXT NOT NULL,
    quota_group TEXT NOT NULL DEFAULT '',
    duration_ms INTEGER NOT NULL DEFAULT 0,
    status_class TEXT NOT NULL,
    usage_json TEXT NOT NULL DEFAULT '{}',
    estimated_spend REAL NOT NULL DEFAULT 0.0,
    fallback_reason TEXT NOT NULL DEFAULT '',
    trace_id TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS llm_cache (
    cache_key TEXT PRIMARY KEY,
    task TEXT NOT NULL,
    route_alias TEXT NOT NULL,
    response_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS import_batches (
    batch_id TEXT PRIMARY KEY,
    source_kind TEXT NOT NULL,
    source_fingerprint TEXT NOT NULL,
    summary_json TEXT NOT NULL,
    conflicts_json TEXT NOT NULL,
    imported_at TEXT NOT NULL
);
"""
