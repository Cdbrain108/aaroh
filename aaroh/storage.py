"""Authoritative SQLite ledger for Aaroh Job Research MCP."""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

from aaroh.ledger_ops import RunsAndQuotaMixin
from aaroh.models import (
    CompanyLead,
    ContactChannel,
    JobObservation,
    MatchBreakdown,
    NormalizedPosting,
    ProfileInput,
    TrackerStatus,
    utc_now_iso,
)
from aaroh.safety import stable_hash
from aaroh.schema import SCHEMA_SQL

DEFAULT_DB_PATH = Path(__file__).resolve().parents[1] / "db" / "aaroh.sqlite"

EXTRA_INDEX_SQL = """
CREATE INDEX IF NOT EXISTS idx_jobs_active ON jobs (active, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_matches_score ON matches (eligibility, score DESC);
CREATE INDEX IF NOT EXISTS idx_runs_started ON runs (started_at DESC);
CREATE INDEX IF NOT EXISTS idx_telemetry_id ON telemetry_events (id DESC);
"""


def trim_job_for_list(job: dict[str, Any], *, desc_limit: int = 400) -> dict[str, Any]:
    """Return an immutable copy of a job row trimmed for fast list/feed JSON responses."""
    raw_desc = str(job.get("description") or "")
    excerpt = str(job.get("description_excerpt") or "").strip()
    if not excerpt and raw_desc:
        excerpt = " ".join(raw_desc.split())[:280]
    trimmed = dict(job)
    trimmed["description"] = raw_desc[:desc_limit]
    trimmed["description_excerpt"] = excerpt
    trimmed["quotes"] = []
    return trimmed


class AarohLedger(RunsAndQuotaMixin):
    """Thread-safe SQLite repository with WAL, BEGIN IMMEDIATE, and monotonic snapshots."""

    def __init__(self, db_path: str | Path | None = None) -> None:
        raw = db_path or os.getenv("AAROH_DB_PATH") or str(DEFAULT_DB_PATH)
        self.db_path = str(raw)
        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._cache_lock = threading.RLock()
        self._cache_version: int = 0
        self._response_cache: dict[str, tuple[int, float, Any]] = {}
        self._memory_conn: sqlite3.Connection | None = None
        if self.db_path == ":memory:":
            self._memory_conn = sqlite3.connect(":memory:", check_same_thread=False)
            self._memory_conn.row_factory = sqlite3.Row
        self.init_schema()

    @property
    def cache_version(self) -> int:
        with self._cache_lock:
            return self._cache_version

    def invalidate_cache(self) -> None:
        """Invalidate in-memory response cache monotonically on ledger writes."""
        with self._cache_lock:
            self._cache_version += 1
            self._response_cache.clear()

    def get_cached(self, key: str, *, ttl_seconds: float = 30.0) -> Any | None:
        """Return a cached response when cache_version and TTL still match."""
        now = time.monotonic()
        with self._cache_lock:
            entry = self._response_cache.get(key)
            if not entry:
                return None
            ver, stored_at, value = entry
            if ver != self._cache_version or (now - stored_at) > ttl_seconds:
                self._response_cache.pop(key, None)
                return None
            return value

    def set_cached(self, key: str, value: Any) -> Any:
        """Store a response in the bounded versioned in-memory cache."""
        with self._cache_lock:
            if len(self._response_cache) >= 64:
                self._response_cache.clear()
            self._response_cache[key] = (self._cache_version, time.monotonic(), value)
            return value

    def _connect(self) -> sqlite3.Connection:
        if self._memory_conn is not None:
            return self._memory_conn
        conn = sqlite3.connect(self.db_path, timeout=15.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout = 5000;")
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA synchronous = NORMAL;")
        conn.execute("PRAGMA cache_size = -16000;")
        conn.execute("PRAGMA temp_store = MEMORY;")
        return conn

    @contextmanager
    def read_conn(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            conn = self._connect()
            try:
                yield conn
            finally:
                if self._memory_conn is None:
                    conn.close()

    @contextmanager
    def write_tx(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                yield conn
                conn.commit()
                self.invalidate_cache()
            except Exception:
                conn.rollback()
                raise
            finally:
                if self._memory_conn is None:
                    conn.close()

    def init_schema(self) -> None:
        with self.write_tx() as conn:
            conn.executescript(SCHEMA_SQL)
            conn.executescript(EXTRA_INDEX_SQL)

    def close(self) -> None:
        with self._lock:
            if self._memory_conn is not None:
                self._memory_conn.close()
                self._memory_conn = None

    def save_profile(self, profile: ProfileInput) -> dict[str, Any]:
        payload = profile.model_dump()
        version = stable_hash(json.dumps(payload, sort_keys=True), 16)
        now = utc_now_iso()
        with self.write_tx() as conn:
            conn.execute(
                """
                INSERT INTO profiles (id, payload_json, profile_version, updated_at)
                VALUES (1, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    payload_json = excluded.payload_json,
                    profile_version = excluded.profile_version,
                    updated_at = excluded.updated_at
                """,
                (json.dumps(payload), version, now),
            )
        return {"profile": payload, "profile_version": version, "updated_at": now}

    def get_profile(self) -> dict[str, Any] | None:
        with self.read_conn() as conn:
            row = conn.execute("SELECT payload_json, profile_version, updated_at FROM profiles WHERE id=1").fetchone()
            if not row:
                return None
            return {"profile": json.loads(row["payload_json"]), "profile_version": row["profile_version"], "updated_at": row["updated_at"]}

    @staticmethod
    def _upsert_company_conn(conn: sqlite3.Connection, lead: CompanyLead, now: str) -> None:
        existing = conn.execute("SELECT * FROM companies WHERE domain = ?", (lead.domain,)).fetchone()
        if existing:
            aliases = sorted(set(json.loads(existing["domain_aliases_json"]) + lead.domain_aliases))
            cities = sorted(set(json.loads(existing["city_tags_json"]) + lead.city_tags))
            boards = sorted(set(json.loads(existing["board_keys_json"]) + lead.board_keys))
            status = "approved" if existing["status"] == "approved" or lead.status == "approved" else lead.status
            conn.execute(
                """
                UPDATE companies SET
                    name = COALESCE(NULLIF(?, ''), name), domain_aliases_json = ?,
                    careers_url = COALESCE(NULLIF(?, ''), careers_url), city_tags_json = ?,
                    source_url = COALESCE(NULLIF(?, ''), source_url), board_keys_json = ?,
                    verified_at = COALESCE(?, verified_at), status = ?, updated_at = ?
                WHERE domain = ?
                """,
                (lead.name, json.dumps(aliases), lead.careers_url, json.dumps(cities), lead.source_url, json.dumps(boards), lead.verified_at, status, now, lead.domain),
            )
        else:
            conn.execute(
                """
                INSERT INTO companies (
                    company_id, name, domain, domain_aliases_json, careers_url,
                    city_tags_json, origin, source_url, board_keys_json, verified_at, status, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    lead.company_id, lead.name, lead.domain, json.dumps(sorted(set(lead.domain_aliases))),
                    lead.careers_url, json.dumps(sorted(set(lead.city_tags))), lead.origin,
                    lead.source_url, json.dumps(sorted(set(lead.board_keys))), lead.verified_at, lead.status, now,
                ),
            )

    def upsert_company(self, lead: CompanyLead) -> None:
        now = utc_now_iso()
        with self.write_tx() as conn:
            self._upsert_company_conn(conn, lead, now)

    def upsert_companies_batch(self, leads: list[CompanyLead]) -> int:
        if not leads:
            return 0
        now = utc_now_iso()
        with self.write_tx() as conn:
            for lead in leads:
                self._upsert_company_conn(conn, lead, now)
        return len(leads)

    def list_companies(self) -> list[dict[str, Any]]:
        with self.read_conn() as conn:
            rows = conn.execute("SELECT * FROM companies ORDER BY status='approved' DESC, name ASC").fetchall()
            return [
                {
                    "company_id": r["company_id"], "name": r["name"], "domain": r["domain"],
                    "domain_aliases": json.loads(r["domain_aliases_json"]), "careers_url": r["careers_url"],
                    "city_tags": json.loads(r["city_tags_json"]), "origin": r["origin"],
                    "source_url": r["source_url"], "board_keys": json.loads(r["board_keys_json"]),
                    "verified_at": r["verified_at"], "status": r["status"], "updated_at": r["updated_at"],
                }
                for r in rows
            ]

    def next_scan_seq(self) -> int:
        with self.write_tx() as conn:
            conn.execute("UPDATE counters SET value = value + 1 WHERE name = 'scan_seq'")
            return int(conn.execute("SELECT value FROM counters WHERE name = 'scan_seq'").fetchone()["value"])

    def record_source_result(
        self,
        *,
        source_id: str,
        company_id: str,
        provider: str,
        board_slug: str,
        kind: str,
        run_id: str,
        scan_seq: int,
        postings: list[NormalizedPosting] | None,
        completeness: str,
        etag: str | None = None,
        last_modified: str | None = None,
        error: str | None = None,
        next_due_hours: float = 8.0,
    ) -> dict[str, Any]:
        """Persist source snapshot & postings transactionally respecting monotonic scan order."""
        now = utc_now_iso()
        now_dt = datetime.now(timezone.utc)
        with self.write_tx() as conn:
            prev = conn.execute("SELECT * FROM sources WHERE source_id = ?", (source_id,)).fetchone()
            if prev and prev["last_scan_seq"] > scan_seq:
                return {"source_id": source_id, "ignored_stale": True, "scan_seq": scan_seq}

            prev_failures = int(prev["failure_count"]) if prev else 0
            if postings is not None and error is None:
                failure_count = 0
                last_success = now
                next_due = (now_dt + timedelta(hours=next_due_hours)).replace(microsecond=0).isoformat().replace("+00:00", "Z")
                outcome = "ok" if completeness == "complete" else "partial"
                item_count = len(postings)
            else:
                failure_count = prev_failures + 1
                last_success = prev["last_success_at"] if prev else None
                backoff_mins = min(720, 15 * (2 ** min(failure_count - 1, 5)))
                next_due = (now_dt + timedelta(minutes=backoff_mins)).replace(microsecond=0).isoformat().replace("+00:00", "Z")
                outcome = "error"
                item_count = int(prev["last_item_count"]) if prev else 0

            conn.execute(
                """
                INSERT INTO sources (
                    source_id, company_id, provider, board_slug, kind, etag, last_modified,
                    last_checked_at, last_success_at, next_due_at, failure_count, last_error,
                    last_scan_seq, snapshot_completeness, last_item_count
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(source_id) DO UPDATE SET
                    company_id = excluded.company_id,
                    etag = COALESCE(excluded.etag, sources.etag),
                    last_modified = COALESCE(excluded.last_modified, sources.last_modified),
                    last_checked_at = excluded.last_checked_at,
                    last_success_at = COALESCE(excluded.last_success_at, sources.last_success_at),
                    next_due_at = excluded.next_due_at, failure_count = excluded.failure_count,
                    last_error = excluded.last_error, last_scan_seq = excluded.last_scan_seq,
                    snapshot_completeness = excluded.snapshot_completeness, last_item_count = excluded.last_item_count
                """,
                (source_id, company_id, provider, board_slug, kind, etag, last_modified, now, last_success, next_due, failure_count, error, scan_seq, completeness, item_count),
            )
            conn.execute(
                "INSERT INTO source_snapshots (snapshot_id, source_id, run_id, scan_seq, checked_at, etag, last_modified, completeness, outcome, item_count, error) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (f"snap-{uuid.uuid4().hex[:12]}", source_id, run_id, scan_seq, now, etag, last_modified, completeness, outcome, len(postings or []), error),
            )

            seen_ids: set[str] = set()
            if postings is not None:
                for p in postings:
                    seen_ids.add(p.job_id)
                    self._upsert_job_conn(conn, p, now)
                if completeness == "complete" and error is None:
                    existing_rows = conn.execute("SELECT job_id FROM jobs WHERE source_id = ? AND active = 1 AND imported = 0", (source_id,)).fetchall()
                    for row in existing_rows:
                        if row["job_id"] not in seen_ids:
                            conn.execute("UPDATE jobs SET active = 0, listing_verification = 'closed', last_checked_at = ?, updated_at = ? WHERE job_id = ?", (now, now, row["job_id"]))
                elif error is not None or completeness == "partial":
                    placeholders = ",".join("?" for _ in seen_ids) if seen_ids else "''"
                    params = (now, now, source_id, *seen_ids) if seen_ids else (now, now, source_id)
                    conn.execute(f"UPDATE jobs SET listing_verification = 'stale_partial', last_checked_at = ?, updated_at = ? WHERE source_id = ? AND active = 1 AND job_id NOT IN ({placeholders})", params)
            else:
                conn.execute("UPDATE jobs SET listing_verification = 'stale_partial', last_checked_at = ?, updated_at = ? WHERE source_id = ? AND active = 1", (now, now, source_id))

            return {"source_id": source_id, "outcome": outcome, "count": len(postings or []), "error": error}

    def _upsert_job_conn(self, conn: sqlite3.Connection, p: NormalizedPosting, now: str) -> None:
        content_hash = stable_hash(
            json.dumps({"title": p.title, "location": p.location, "work_mode": p.work_mode, "description": p.description, "apply_url": p.official_apply_url, "pay": [p.pay_min, p.pay_max, p.pay_currency, p.pay_period]}, sort_keys=True),
            20,
        )
        existing = conn.execute("SELECT first_seen_at, description FROM jobs WHERE job_id = ?", (p.job_id,)).fetchone()
        first_seen = existing["first_seen_at"] if existing else now
        desc = p.description if len(p.description or "") >= 120 or not existing else (existing["description"] or p.description)
        conn.execute(
            """
            INSERT INTO jobs (
                job_id, source_id, company_id, company, company_domain, requisition_id,
                title, location, work_mode, remote_scope, description, official_apply_url,
                source_url, posted_at, posted_at_precision, first_seen_at, last_seen_at,
                last_checked_at, last_success_at, listing_verification, apply_url_verification,
                snapshot_completeness, content_hash, pay_min, pay_max, pay_currency, pay_period,
                experience_min_years, experience_max_years, experience_raw, quotes_json,
                active, imported, is_synthetic, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(job_id) DO UPDATE SET
                source_id = excluded.source_id, company_id = excluded.company_id, company = excluded.company,
                company_domain = COALESCE(NULLIF(excluded.company_domain, ''), jobs.company_domain),
                requisition_id = COALESCE(NULLIF(excluded.requisition_id, ''), jobs.requisition_id),
                title = excluded.title, location = COALESCE(NULLIF(excluded.location, ''), jobs.location),
                work_mode = CASE WHEN excluded.work_mode != 'unknown' THEN excluded.work_mode ELSE jobs.work_mode END,
                remote_scope = CASE WHEN excluded.remote_scope != 'unknown' THEN excluded.remote_scope ELSE jobs.remote_scope END,
                description = ?, official_apply_url = excluded.official_apply_url,
                source_url = COALESCE(NULLIF(excluded.source_url, ''), jobs.source_url),
                posted_at = COALESCE(excluded.posted_at, jobs.posted_at),
                posted_at_precision = CASE WHEN excluded.posted_at IS NOT NULL THEN excluded.posted_at_precision ELSE jobs.posted_at_precision END,
                last_seen_at = excluded.last_seen_at, last_checked_at = excluded.last_checked_at,
                last_success_at = excluded.last_success_at, listing_verification = excluded.listing_verification,
                apply_url_verification = excluded.apply_url_verification, snapshot_completeness = excluded.snapshot_completeness,
                content_hash = excluded.content_hash,
                pay_min = COALESCE(excluded.pay_min, jobs.pay_min), pay_max = COALESCE(excluded.pay_max, jobs.pay_max),
                pay_currency = COALESCE(excluded.pay_currency, jobs.pay_currency), pay_period = COALESCE(excluded.pay_period, jobs.pay_period),
                experience_min_years = COALESCE(excluded.experience_min_years, jobs.experience_min_years),
                experience_max_years = COALESCE(excluded.experience_max_years, jobs.experience_max_years),
                experience_raw = COALESCE(NULLIF(excluded.experience_raw, ''), jobs.experience_raw),
                quotes_json = excluded.quotes_json, active = 1, updated_at = excluded.updated_at
            """,
            (
                p.job_id, p.source_id, p.company_id, p.company, p.company_domain, p.requisition_id,
                p.title, p.location, p.work_mode, p.remote_scope, desc, p.official_apply_url,
                p.source_url, p.posted_at, p.posted_at_precision, first_seen, now, now, now,
                p.listing_verification.value, p.apply_url_verification.value, p.snapshot_completeness,
                content_hash, p.pay_min, p.pay_max, p.pay_currency, p.pay_period,
                p.experience_min_years, p.experience_max_years, p.experience_raw,
                json.dumps([q.model_dump() for q in p.quotes]), 1, 1 if p.imported else 0, 1 if p.is_synthetic else 0, now, desc,
            ),
        )
        conn.execute(
            "INSERT OR IGNORE INTO tracker_state (job_id, status, note, recorded_by, updated_at) VALUES (?, 'new', '', 'System', ?)",
            (p.job_id, now),
        )

    def upsert_jobs_direct(self, postings: list[NormalizedPosting]) -> None:
        now = utc_now_iso()
        with self.write_tx() as conn:
            for p in postings:
                self._upsert_job_conn(conn, p, now)

    def record_observation(self, obs: JobObservation) -> None:
        with self.write_tx() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO job_observations (observation_id, job_id, run_id, source_id, source_type, source_url, official_apply_url, checked_at, snapshot_completeness, posted_at, posted_at_precision, quotes_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (obs.observation_id, obs.job_id, obs.run_id, obs.source_id, obs.source_type, obs.source_url, obs.official_apply_url, obs.checked_at, obs.snapshot_completeness, obs.posted_at, obs.posted_at_precision, json.dumps([q.model_dump() for q in obs.quotes])),
            )

    def record_alias(self, *, alias_key: str, canonical_job_id: str, source_id: str, source_url: str, status: str = "confirmed", similarity_reason: str = "") -> None:
        with self.write_tx() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO job_aliases (alias_key, canonical_job_id, source_id, source_url, status, similarity_reason, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (alias_key, canonical_job_id, source_id, source_url, status, similarity_reason, utc_now_iso()),
            )

    def save_match(self, *, job_id: str, content_hash: str, profile_version: str, policy_version: str, matcher_version: str, breakdown: MatchBreakdown) -> None:
        self.save_matches_batch([{
            "job_id": job_id, "content_hash": content_hash, "profile_version": profile_version,
            "policy_version": policy_version, "matcher_version": matcher_version, "breakdown": breakdown,
        }])

    def save_matches_batch(self, entries: list[dict[str, Any]]) -> None:
        if not entries:
            return
        now = utc_now_iso()
        with self.write_tx() as conn:
            conn.executemany(
                """
                INSERT INTO matches (job_id, content_hash, profile_version, policy_version, matcher_version, eligibility, score, known_evidence_coverage, breakdown_json, computed_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(job_id) DO UPDATE SET
                    content_hash = excluded.content_hash, profile_version = excluded.profile_version,
                    policy_version = excluded.policy_version, matcher_version = excluded.matcher_version,
                    eligibility = excluded.eligibility, score = excluded.score,
                    known_evidence_coverage = excluded.known_evidence_coverage, breakdown_json = excluded.breakdown_json, computed_at = excluded.computed_at
                """,
                [
                    (
                        e["job_id"], e["content_hash"], e["profile_version"], e["policy_version"],
                        e["matcher_version"], e["breakdown"].eligibility.value, e["breakdown"].score,
                        e["breakdown"].known_evidence_coverage, e["breakdown"].model_dump_json(), now,
                    )
                    for e in entries
                ],
            )

    def set_tracker_statuses_batch(self, updates: list[dict[str, Any]]) -> int:
        if not updates:
            return 0
        allowed = {s.value for s in TrackerStatus}
        count = 0
        now = utc_now_iso()
        with self.write_tx() as conn:
            for item in updates:
                jid = item["job_id"]
                status_val = item["status"].value if isinstance(item["status"], TrackerStatus) else str(item["status"])
                if status_val not in allowed:
                    continue
                if not conn.execute("SELECT job_id FROM jobs WHERE job_id = ?", (jid,)).fetchone():
                    continue
                note = item.get("note")
                prev = conn.execute("SELECT note FROM tracker_state WHERE job_id = ?", (jid,)).fetchone()
                final_note = prev["note"] if note is None and prev else (note or "")
                recorded_by = item.get("recorded_by", "Candidate")
                ts = item.get("updated_at") or now
                conn.execute(
                    "INSERT INTO tracker_state (job_id, status, note, recorded_by, updated_at) VALUES (?, ?, ?, ?, ?) ON CONFLICT(job_id) DO UPDATE SET status = excluded.status, note = excluded.note, recorded_by = excluded.recorded_by, updated_at = excluded.updated_at",
                    (jid, status_val, final_note, recorded_by, ts),
                )
                conn.execute(
                    "INSERT INTO tracker_events (job_id, status, note, recorded_by, created_at) VALUES (?, ?, ?, ?, ?)",
                    (jid, status_val, final_note, recorded_by, ts),
                )
                count += 1
        return count

    def set_tracker_status(self, job_id: str, status: TrackerStatus | str, *, note: str | None = None, recorded_by: str = "Candidate", updated_at: str | None = None) -> dict[str, Any]:
        status_val = status.value if isinstance(status, TrackerStatus) else str(status)
        if status_val not in {s.value for s in TrackerStatus}:
            raise ValueError(f"Unsupported tracker status: {status_val}")
        ts = updated_at or utc_now_iso()
        with self.write_tx() as conn:
            if not conn.execute("SELECT job_id FROM jobs WHERE job_id = ?", (job_id,)).fetchone():
                raise KeyError(f"Job not found: {job_id}")
            prev = conn.execute("SELECT note FROM tracker_state WHERE job_id = ?", (job_id,)).fetchone()
            final_note = prev["note"] if note is None and prev else (note or "")
            conn.execute(
                "INSERT INTO tracker_state (job_id, status, note, recorded_by, updated_at) VALUES (?, ?, ?, ?, ?) ON CONFLICT(job_id) DO UPDATE SET status = excluded.status, note = excluded.note, recorded_by = excluded.recorded_by, updated_at = excluded.updated_at",
                (job_id, status_val, final_note, recorded_by, ts),
            )
            conn.execute("INSERT INTO tracker_events (job_id, status, note, recorded_by, created_at) VALUES (?, ?, ?, ?, ?)", (job_id, status_val, final_note, recorded_by, ts))
        return {"job_id": job_id, "status": status_val, "note": final_note, "recorded_by": recorded_by, "updated_at": ts}

    def save_contacts(self, channels: list[ContactChannel]) -> None:
        if not channels:
            return
        with self.write_tx() as conn:
            for c in channels:
                conn.execute(
                    "INSERT OR REPLACE INTO contacts (contact_id, company_id, job_id, channel_type, channel_value, provenance, source_url, checked_at, expires_at, status) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (c.contact_id, c.company_id, c.job_id, c.channel_type, c.channel_value, c.provenance, c.source_url, c.checked_at, c.expires_at, c.status),
                )

    def list_contacts(self, company_id: str | None = None) -> list[dict[str, Any]]:
        with self.read_conn() as conn:
            if company_id:
                rows = conn.execute("SELECT * FROM contacts WHERE company_id = ? ORDER BY checked_at DESC", (company_id,)).fetchall()
            else:
                rows = conn.execute("SELECT * FROM contacts ORDER BY checked_at DESC").fetchall()
            return [dict(r) for r in rows]

    def get_job_counts(self) -> dict[str, int]:
        """Compute workspace job, company, and contact counts via SQL aggregation without reading JDs."""
        with self.read_conn() as conn:
            row = conn.execute(
                """
                SELECT
                    COUNT(*) AS total,
                    SUM(CASE WHEN j.active = 1 THEN 1 ELSE 0 END) AS active,
                    SUM(CASE WHEN j.active = 1 AND COALESCE(m.eligibility, '') = 'eligible' THEN 1 ELSE 0 END) AS eligible,
                    SUM(CASE WHEN j.active = 1 AND COALESCE(m.eligibility, '') = 'review_needed' THEN 1 ELSE 0 END) AS review_needed,
                    SUM(CASE WHEN j.active = 1 AND COALESCE(m.eligibility, '') = 'ineligible' THEN 1 ELSE 0 END) AS ineligible,
                    SUM(CASE WHEN COALESCE(t.status, 'new') = 'shortlisted' THEN 1 ELSE 0 END) AS shortlisted,
                    SUM(CASE WHEN COALESCE(t.status, 'new') = 'applied' THEN 1 ELSE 0 END) AS applied
                FROM jobs j
                LEFT JOIN tracker_state t ON t.job_id = j.job_id
                LEFT JOIN matches m ON m.job_id = j.job_id
                """
            ).fetchone()
            comp_cnt = conn.execute("SELECT COUNT(*) FROM companies").fetchone()[0]
            cont_cnt = conn.execute("SELECT COUNT(*) FROM contacts").fetchone()[0]
            return {
                "total": int(row["total"] or 0),
                "active": int(row["active"] or 0),
                "eligible": int(row["eligible"] or 0),
                "review_needed": int(row["review_needed"] or 0),
                "ineligible": int(row["ineligible"] or 0),
                "shortlisted": int(row["shortlisted"] or 0),
                "applied": int(row["applied"] or 0),
                "companies": int(comp_cnt or 0),
                "contacts": int(cont_cnt or 0),
            }

    def list_jobs_with_details_slim(self, *, desc_limit: int = 400) -> list[dict[str, Any]]:
        """List jobs with truncated description previews and empty quotes for fast list/feed endpoints."""
        with self.read_conn() as conn:
            rows = conn.execute(
                """
                SELECT j.job_id, j.source_id, j.company_id, j.company, j.company_domain, j.requisition_id,
                       j.title, j.location, j.work_mode, j.remote_scope,
                       substr(j.description, 1, ?) AS description,
                       j.official_apply_url, j.source_url, j.posted_at, j.posted_at_precision,
                       j.first_seen_at, j.last_seen_at, j.last_checked_at, j.last_success_at,
                       j.listing_verification, j.apply_url_verification, j.snapshot_completeness,
                       j.content_hash, j.pay_min, j.pay_max, j.pay_currency, j.pay_period,
                       j.experience_min_years, j.experience_max_years, j.experience_raw,
                       '[]' AS quotes_json, j.active, j.imported, j.is_synthetic, j.updated_at,
                       COALESCE(t.status, 'new') AS tracker_status, COALESCE(t.note, '') AS tracker_note,
                       t.updated_at AS tracker_updated_at, m.eligibility AS match_eligibility,
                       m.score AS match_score, m.known_evidence_coverage, m.breakdown_json
                FROM jobs j
                LEFT JOIN tracker_state t ON t.job_id = j.job_id
                LEFT JOIN matches m ON m.job_id = j.job_id
                ORDER BY j.active DESC, COALESCE(m.score, 0) DESC, j.title ASC
                """,
                (desc_limit,),
            ).fetchall()
            out: list[dict[str, Any]] = []
            for r in rows:
                d = self._format_job_row(r)
                d["description_excerpt"] = " ".join(str(d.get("description") or "").split())[:280]
                out.append(d)
            return out

    def list_jobs_with_details(self) -> list[dict[str, Any]]:
        with self.read_conn() as conn:
            rows = conn.execute(
                """
                SELECT j.*, COALESCE(t.status, 'new') AS tracker_status, COALESCE(t.note, '') AS tracker_note,
                       t.updated_at AS tracker_updated_at, m.eligibility AS match_eligibility,
                       m.score AS match_score, m.known_evidence_coverage, m.breakdown_json
                FROM jobs j
                LEFT JOIN tracker_state t ON t.job_id = j.job_id
                LEFT JOIN matches m ON m.job_id = j.job_id
                ORDER BY j.active DESC, COALESCE(m.score, 0) DESC, j.title ASC
                """
            ).fetchall()
            return [self._format_job_row(r) for r in rows]

    def get_job_detail(self, job_id: str) -> dict[str, Any] | None:
        with self.read_conn() as conn:
            row = conn.execute(
                """
                SELECT j.*, COALESCE(t.status, 'new') AS tracker_status, COALESCE(t.note, '') AS tracker_note,
                       t.updated_at AS tracker_updated_at, m.eligibility AS match_eligibility,
                       m.score AS match_score, m.known_evidence_coverage, m.breakdown_json
                FROM jobs j
                LEFT JOIN tracker_state t ON t.job_id = j.job_id
                LEFT JOIN matches m ON m.job_id = j.job_id
                WHERE j.job_id = ?
                """,
                (job_id,),
            ).fetchone()
            if not row:
                return None
            d = self._format_job_row(row)
            obs = conn.execute("SELECT * FROM job_observations WHERE job_id = ? ORDER BY checked_at DESC", (job_id,)).fetchall()
            d["observations"] = [{**dict(o), "quotes": json.loads(o["quotes_json"] or "[]")} for o in obs]
            d["aliases"] = [dict(a) for a in conn.execute("SELECT * FROM job_aliases WHERE canonical_job_id = ?", (job_id,)).fetchall()]
            d["tracker_history"] = [dict(e) for e in conn.execute("SELECT * FROM tracker_events WHERE job_id = ? ORDER BY event_id DESC", (job_id,)).fetchall()]
            d["contacts"] = [dict(c) for c in conn.execute("SELECT * FROM contacts WHERE company_id = ?", (d["company_id"],)).fetchall()]
            return d

    @staticmethod
    def _format_job_row(row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        d["quotes"] = json.loads(d.pop("quotes_json") or "[]")
        d["breakdown"] = json.loads(d.pop("breakdown_json")) if d.get("breakdown_json") else None
        d["active"] = bool(d["active"])
        d["imported"] = bool(d["imported"])
        d["is_synthetic"] = bool(d["is_synthetic"])
        return d

    def list_sources(self) -> list[dict[str, Any]]:
        with self.read_conn() as conn:
            return [dict(r) for r in conn.execute("SELECT * FROM sources ORDER BY last_checked_at DESC, source_id ASC").fetchall()]

    def list_ambiguous_aliases(self) -> list[dict[str, Any]]:
        with self.read_conn() as conn:
            return [dict(r) for r in conn.execute("SELECT * FROM job_aliases WHERE status = 'review_candidate' ORDER BY created_at DESC").fetchall()]

    def list_oldest_checked_active_jobs(self, *, limit: int = 25) -> list[dict[str, Any]]:
        """Return active jobs ordered by oldest verification timestamp so verification rotates continuously."""
        with self.read_conn() as conn:
            rows = conn.execute(
                """
                SELECT job_id, source_id, official_apply_url, source_url, posted_at,
                       listing_verification, apply_url_verification, last_checked_at
                FROM jobs
                WHERE active = 1 AND is_synthetic = 0
                ORDER BY COALESCE(last_checked_at, '') ASC, first_seen_at DESC
                LIMIT ?
                """,
                (max(1, min(100, int(limit))),),
            ).fetchall()
            return [dict(r) for r in rows]

    def update_posting_verification_batch(self, updates: list[dict[str, Any]]) -> int:
        """Persist fresh HTTP/JSON-LD verification status and timestamps for checked postings."""
        if not updates:
            return 0
        now = utc_now_iso()
        with self.write_tx() as conn:
            for u in updates:
                conn.execute(
                    """
                    UPDATE jobs SET
                        listing_verification = COALESCE(?, listing_verification),
                        apply_url_verification = COALESCE(?, apply_url_verification),
                        posted_at = COALESCE(?, posted_at),
                        posted_at_precision = CASE WHEN ? IS NOT NULL THEN 'exact' ELSE posted_at_precision END,
                        active = COALESCE(?, active),
                        last_checked_at = ?,
                        last_success_at = CASE WHEN ? = 'verified_open' THEN ? ELSE last_success_at END,
                        updated_at = ?
                    WHERE job_id = ?
                    """,
                    (
                        u.get("listing_verification"),
                        u.get("apply_url_verification"),
                        u.get("posted_at"),
                        u.get("posted_at"),
                        u.get("active"),
                        u.get("checked_at") or now,
                        u.get("listing_verification"),
                        u.get("checked_at") or now,
                        now,
                        u["job_id"],
                    ),
                )
        return len(updates)
