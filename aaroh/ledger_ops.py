"""Runs, leases, quota counters, telemetry, and LLM cache repository mixin."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any

from aaroh.models import utc_now_iso


def parse_iso(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None


class RunsAndQuotaMixin:
    """Mixin providing run lifecycle, leases, quotas, telemetry, and cache operations."""

    def create_or_get_run(self, *, run_id: str, mode: str, spec_json: str, idempotency_key: str | None = None) -> dict[str, Any]:
        now = utc_now_iso()
        with self.write_tx() as conn:  # type: ignore[attr-defined]
            if idempotency_key:
                existing = conn.execute("SELECT * FROM runs WHERE idempotency_key = ?", (idempotency_key,)).fetchone()
                if existing:
                    return self._format_run(existing)
            conn.execute(
                "INSERT INTO runs (run_id, idempotency_key, mode, status, spec_json, started_at) VALUES (?, ?, ?, 'queued', ?, ?)",
                (run_id, idempotency_key, mode, spec_json, now),
            )
            row = conn.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
            return self._format_run(row)

    def claim_next_run(self, worker_id: str, lease_seconds: int = 120) -> dict[str, Any] | None:
        now_dt = datetime.now(timezone.utc)
        now = now_dt.replace(microsecond=0).isoformat().replace("+00:00", "Z")
        lease_exp = (now_dt + timedelta(seconds=lease_seconds)).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        with self.write_tx() as conn:  # type: ignore[attr-defined]
            row = conn.execute(
                """
                SELECT * FROM runs
                WHERE (status = 'queued')
                   OR (status = 'running' AND lease_expires_at IS NOT NULL AND lease_expires_at < ?)
                ORDER BY started_at ASC LIMIT 1
                """,
                (now,),
            ).fetchone()
            if not row:
                return None
            conn.execute(
                "UPDATE runs SET status = 'running', worker_id = ?, heartbeat_at = ?, lease_expires_at = ? WHERE run_id = ?",
                (worker_id, now, lease_exp, row["run_id"]),
            )
            return self._format_run(conn.execute("SELECT * FROM runs WHERE run_id = ?", (row["run_id"],)).fetchone())

    def heartbeat_run(self, run_id: str, worker_id: str, lease_seconds: int = 120) -> None:
        now_dt = datetime.now(timezone.utc)
        now = now_dt.replace(microsecond=0).isoformat().replace("+00:00", "Z")
        lease_exp = (now_dt + timedelta(seconds=lease_seconds)).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        with self.write_tx() as conn:  # type: ignore[attr-defined]
            conn.execute(
                "UPDATE runs SET heartbeat_at = ?, lease_expires_at = ? WHERE run_id = ? AND worker_id = ?",
                (now, lease_exp, run_id, worker_id),
            )

    def request_cancel_run(self, run_id: str) -> dict[str, Any] | None:
        with self.write_tx() as conn:  # type: ignore[attr-defined]
            row = conn.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
            if not row:
                return None
            conn.execute("UPDATE runs SET cancel_requested = 1 WHERE run_id = ?", (run_id,))
            if row["status"] == "queued":
                conn.execute("UPDATE runs SET status = 'cancelled', finished_at = ? WHERE run_id = ?", (utc_now_iso(), run_id))
            return self._format_run(conn.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone())

    def is_cancel_requested(self, run_id: str) -> bool:
        with self.read_conn() as conn:  # type: ignore[attr-defined]
            row = conn.execute("SELECT cancel_requested FROM runs WHERE run_id = ?", (run_id,)).fetchone()
            return bool(row and row["cancel_requested"])

    def complete_run(
        self,
        run_id: str,
        *,
        status: str,
        summary: dict[str, Any],
        next_due_at: str | None = None,
        error: str | None = None,
    ) -> None:
        with self.write_tx() as conn:  # type: ignore[attr-defined]
            conn.execute(
                "UPDATE runs SET status = ?, summary_json = ?, finished_at = ?, next_due_at = ?, error = ? WHERE run_id = ?",
                (status, json.dumps(summary), utc_now_iso(), next_due_at, error, run_id),
            )

    def append_run_event(self, run_id: str, stage: str, event_type: str, payload: dict[str, Any]) -> None:
        with self.write_tx() as conn:  # type: ignore[attr-defined]
            conn.execute(
                "INSERT INTO run_events (run_id, stage, event_type, payload_json, created_at) VALUES (?, ?, ?, ?, ?)",
                (run_id, stage, event_type, json.dumps(payload), utc_now_iso()),
            )

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        with self.read_conn() as conn:  # type: ignore[attr-defined]
            row = conn.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
            return self._format_run(row) if row else None

    def list_runs(self, limit: int = 25) -> list[dict[str, Any]]:
        with self.read_conn() as conn:  # type: ignore[attr-defined]
            rows = conn.execute("SELECT * FROM runs ORDER BY started_at DESC LIMIT ?", (limit,)).fetchall()
            return [self._format_run(r) for r in rows]

    def list_run_events(self, run_id: str, after_id: int = 0) -> list[dict[str, Any]]:
        with self.read_conn() as conn:  # type: ignore[attr-defined]
            rows = conn.execute(
                "SELECT * FROM run_events WHERE run_id = ? AND event_id > ? ORDER BY event_id ASC",
                (run_id, after_id),
            ).fetchall()
            return [{**dict(r), "payload": json.loads(r["payload_json"])} for r in rows]

    @staticmethod
    def _format_run(row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        d["spec"] = json.loads(d.pop("spec_json") or "{}")
        d["summary"] = json.loads(d.pop("summary_json") or "{}")
        d["cancel_requested"] = bool(d["cancel_requested"])
        return d

    def reserve_quota(
        self,
        *,
        quota_key: str,
        period_key: str,
        units: int = 1,
        budget_units: int = 250,
        usd: float = 0.0,
        budget_usd: float = 5.0,
    ) -> tuple[bool, str]:
        now_dt = datetime.now(timezone.utc)
        now = now_dt.replace(microsecond=0).isoformat().replace("+00:00", "Z")
        with self.write_tx() as conn:  # type: ignore[attr-defined]
            row = conn.execute(
                "SELECT * FROM quota_counters WHERE quota_key = ? AND period_key = ?",
                (quota_key, period_key),
            ).fetchone()
            if row:
                if row["disabled_reason"]:
                    return False, f"disabled:{row['disabled_reason']}"
                cd = parse_iso(row["cooldown_until"])
                if cd and cd > now_dt:
                    return False, f"cooldown_until:{row['cooldown_until']}"
                if budget_units > 0 and int(row["used_units"]) + units > budget_units:
                    return False, "unit_budget_exhausted"
                if budget_usd > 0 and float(row["used_usd"]) + usd > budget_usd:
                    return False, "usd_budget_exhausted"
                conn.execute(
                    """
                    UPDATE quota_counters
                    SET used_units = used_units + ?, used_usd = used_usd + ?,
                        budget_units = ?, budget_usd = ?, updated_at = ?
                    WHERE quota_key = ? AND period_key = ?
                    """,
                    (units, usd, budget_units, budget_usd, now, quota_key, period_key),
                )
            else:
                if (budget_units > 0 and units > budget_units) or (budget_usd > 0 and usd > budget_usd):
                    return False, "budget_exceeded"
                conn.execute(
                    """
                    INSERT INTO quota_counters (
                        quota_key, period_key, used_units, budget_units, used_usd, budget_usd, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (quota_key, period_key, units, budget_units, usd, budget_usd, now),
                )
            return True, "ok"

    def reconcile_quota(self, *, quota_key: str, period_key: str, delta_units: int = 0, delta_usd: float = 0.0) -> None:
        with self.write_tx() as conn:  # type: ignore[attr-defined]
            conn.execute(
                "UPDATE quota_counters SET used_units = MAX(0, used_units + ?), used_usd = MAX(0.0, used_usd + ?), updated_at = ? WHERE quota_key = ? AND period_key = ?",
                (delta_units, delta_usd, utc_now_iso(), quota_key, period_key),
            )

    def set_quota_cooldown(self, quota_key: str, period_key: str, seconds: int) -> str:
        until = (datetime.now(timezone.utc) + timedelta(seconds=max(1, seconds))).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        with self.write_tx() as conn:  # type: ignore[attr-defined]
            conn.execute(
                """
                INSERT INTO quota_counters (quota_key, period_key, cooldown_until, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(quota_key, period_key) DO UPDATE SET cooldown_until = excluded.cooldown_until, updated_at = excluded.updated_at
                """,
                (quota_key, period_key, until, utc_now_iso()),
            )
        return until

    def disable_quota_lane(self, quota_key: str, period_key: str, reason: str) -> None:
        with self.write_tx() as conn:  # type: ignore[attr-defined]
            conn.execute(
                """
                INSERT INTO quota_counters (quota_key, period_key, disabled_reason, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(quota_key, period_key) DO UPDATE SET disabled_reason = excluded.disabled_reason, updated_at = excluded.updated_at
                """,
                (quota_key, period_key, reason, utc_now_iso()),
            )

    def list_quotas(self) -> list[dict[str, Any]]:
        with self.read_conn() as conn:  # type: ignore[attr-defined]
            return [dict(r) for r in conn.execute("SELECT * FROM quota_counters ORDER BY updated_at DESC").fetchall()]

    def record_telemetry(
        self,
        *,
        run_id: str,
        category: str,
        provider: str,
        tool_or_route: str,
        quota_group: str = "",
        duration_ms: int = 0,
        status_class: str = "ok",
        usage: dict[str, Any] | None = None,
        estimated_spend: float = 0.0,
        fallback_reason: str = "",
        trace_id: str = "",
    ) -> None:
        with self.write_tx() as conn:  # type: ignore[attr-defined]
            conn.execute(
                """
                INSERT INTO telemetry_events (
                    run_id, category, provider, tool_or_route, quota_group, duration_ms,
                    status_class, usage_json, estimated_spend, fallback_reason, trace_id, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id, category, provider, tool_or_route, quota_group, duration_ms,
                    status_class, json.dumps(usage or {}), estimated_spend, fallback_reason, trace_id, utc_now_iso(),
                ),
            )

    def list_telemetry(self, run_id: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        with self.read_conn() as conn:  # type: ignore[attr-defined]
            if run_id:
                rows = conn.execute("SELECT * FROM telemetry_events WHERE run_id = ? ORDER BY id DESC LIMIT ?", (run_id, limit)).fetchall()
            else:
                rows = conn.execute("SELECT * FROM telemetry_events ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
            return [{**dict(r), "usage": json.loads(r["usage_json"] or "{}")} for r in rows]

    def get_llm_cache(self, cache_key: str) -> dict[str, Any] | None:
        with self.read_conn() as conn:  # type: ignore[attr-defined]
            row = conn.execute("SELECT * FROM llm_cache WHERE cache_key = ?", (cache_key,)).fetchone()
            if not row:
                return None
            return {
                "cache_key": row["cache_key"],
                "task": row["task"],
                "route_alias": row["route_alias"],
                "response": json.loads(row["response_json"]),
                "created_at": row["created_at"],
            }

    def set_llm_cache(self, cache_key: str, task: str, route_alias: str, response: dict[str, Any]) -> None:
        with self.write_tx() as conn:  # type: ignore[attr-defined]
            conn.execute(
                "INSERT OR REPLACE INTO llm_cache (cache_key, task, route_alias, response_json, created_at) VALUES (?, ?, ?, ?, ?)",
                (cache_key, task, route_alias, json.dumps(response), utc_now_iso()),
            )

    def record_import_batch(self, batch_id: str, source_kind: str, fingerprint: str, summary: dict, conflicts: list) -> None:
        with self.write_tx() as conn:  # type: ignore[attr-defined]
            conn.execute(
                "INSERT OR REPLACE INTO import_batches (batch_id, source_kind, source_fingerprint, summary_json, conflicts_json, imported_at) VALUES (?, ?, ?, ?, ?, ?)",
                (batch_id, source_kind, fingerprint, json.dumps(summary), json.dumps(conflicts), utc_now_iso()),
            )
