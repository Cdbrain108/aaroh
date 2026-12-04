"""Continuous Auto-Run discovery scheduler + deep resume similarity refresh for Aaroh."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from aaroh.checkpointer import SqliteCheckpointSaver
from aaroh.graph import create_run_record, execute_run
from aaroh.legacy_bridge import (
    build_original_aaroh_profile,
    get_legacy_walkins,
    invalidate_legacy_caches,
    recompute_all_matches,
    sync_legacy_workspace,
)
from aaroh.mail_mcp import (
    create_mail_mcp_server,
    deliver_resume_mail_digest,
    load_mail_digest_config,
    public_mail_digest_view,
    save_mail_digest_config,
)
from aaroh.matching import sort_ranked_jobs
from aaroh.models import ProfileInput, RunMode, RunRequest, utc_now_iso
from aaroh.storage import AarohLedger, DEFAULT_DB_PATH

logger = logging.getLogger("aaroh.autorun")
ROOT = Path(__file__).resolve().parents[1]
AUTORUN_CONFIG_PATH = ROOT / "config" / "aaroh_autorun.json"


def _resolve_state_path(ledger: AarohLedger, demo: bool) -> Path | None:
    if demo or ledger.db_path == ":memory:":
        return None
    dbp = Path(ledger.db_path).resolve()
    if dbp == DEFAULT_DB_PATH.resolve():
        return AUTORUN_CONFIG_PATH
    return dbp.with_name("aaroh_autorun.json")


def _default_state(demo: bool) -> dict[str, Any]:
    env_disabled = os.getenv("DISABLE_SCHEDULER", "false").strip().lower() == "true"
    default_enabled = (not demo) and (not env_disabled) and os.getenv("AAROH_AUTO_RUN", "true").strip().lower() == "true"
    interval_min = max(15, min(720, int(os.getenv("AAROH_AUTORUN_MINUTES", "60") or 60)))
    walkin_min = max(60, min(1440, int(os.getenv("AAROH_WALKIN_MINUTES", "360") or 360)))
    now_iso = datetime.now(timezone.utc).isoformat() if default_enabled else None
    return {
        "enabled": default_enabled,
        "interval_minutes": interval_min,
        "walkin_interval_minutes": walkin_min,
        "cities": ["Bengaluru", "Hyderabad", "Pune"],
        "include_legacy_scouts": True,
        "include_v2_ats": True,
        "running": False,
        "last_run_at": None,
        "next_run_at": now_iso,
        "last_status": "idle",
        "last_error": "",
        "last_summary": {},
        "walkin_last_run_at": None,
        "walkin_next_run_at": now_iso,
        "walkin_last_status": "idle",
        "walkin_last_summary": {},
    }


def _is_due(due_raw: str | None) -> bool:
    if not due_raw:
        return True
    try:
        dt = datetime.fromisoformat(str(due_raw).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return datetime.now(timezone.utc) >= dt
    except ValueError:
        return True


def load_autorun_state(ledger: AarohLedger, *, demo: bool = False) -> dict[str, Any]:
    base = _default_state(demo)
    path = _resolve_state_path(ledger, demo)
    if path and path.is_file():
        try:
            stored = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(stored, dict):
                base.update({k: v for k, v in stored.items() if k in base})
        except (OSError, ValueError):
            pass
    if demo:
        base["enabled"] = False
    return base


def save_autorun_state(ledger: AarohLedger, state: dict[str, Any], *, demo: bool = False) -> dict[str, Any]:
    path = _resolve_state_path(ledger, demo)
    if path:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, indent=2), encoding="utf-8")
        tmp.replace(path)
    return dict(state)


class AutoRunSupervisor:
    """Owns serialized continuous discovery cycles, 6h walk-in scout, and Mail MCP digest."""

    def __init__(self, ledger: AarohLedger, checkpointer: SqliteCheckpointSaver, legacy_path: Path, *, demo: bool) -> None:
        self.ledger = ledger
        self.checkpointer = checkpointer
        self.legacy_path = legacy_path
        self.demo = demo
        self._lock = asyncio.Lock()
        self._walkin_lock = asyncio.Lock()
        self.state = load_autorun_state(ledger, demo=demo)
        self.state["running"] = False
        self.mail_config = load_mail_digest_config(ledger, demo=demo)

    def status(self) -> dict[str, Any]:
        return {**self.state, "busy": self._lock.locked(), "walkin_busy": self._walkin_lock.locked()}

    def get_mail_digest_config(self, *, mask_email: bool = False) -> dict[str, Any]:
        return public_mail_digest_view(self.mail_config, mask_email=mask_email)

    def configure_mail_digest(self, **updates: Any) -> dict[str, Any]:
        if self.demo:
            self.mail_config["enabled"] = False
            return self.get_mail_digest_config()
        if updates.get("recipient_email") is not None:
            self.mail_config["recipient_email"] = str(updates["recipient_email"]).strip()
        if updates.get("interval_minutes") is not None:
            mins = max(15, min(1440, int(updates["interval_minutes"])))
            self.mail_config["interval_minutes"] = mins
            if self.mail_config.get("enabled"):
                self.mail_config["next_send_at"] = (datetime.now(timezone.utc) + timedelta(minutes=mins)).isoformat()
        if updates.get("enabled") is not None:
            en = bool(updates["enabled"])
            self.mail_config["enabled"] = en
            if en and not self.mail_config.get("next_send_at"):
                mins = int(self.mail_config.get("interval_minutes") or 180)
                self.mail_config["next_send_at"] = (datetime.now(timezone.utc) + timedelta(minutes=mins)).isoformat()
        if updates.get("fresher_only") is not None:
            self.mail_config["fresher_only"] = bool(updates["fresher_only"])
        if updates.get("max_jobs") is not None:
            self.mail_config["max_jobs"] = max(3, min(25, int(updates["max_jobs"])))
        if updates.get("resume_text") is not None:
            self.mail_config["resume_text"] = str(updates["resume_text"])[:100_000]
        if updates.get("skills") is not None:
            self.mail_config["skills"] = [str(s).strip() for s in (updates["skills"] or []) if str(s).strip()][:40]
        if updates.get("resume_filename") is not None:
            self.mail_config["resume_filename"] = str(updates["resume_filename"])[:160]
        save_mail_digest_config(self.ledger, self.mail_config, demo=self.demo)
        self.ledger.invalidate_cache()
        return self.get_mail_digest_config()

    async def send_mail_digest_now(
        self,
        *,
        recipient_email: str | None = None,
        fresher_only: bool | None = None,
        resume_text: str | None = None,
        skills: list[str] | None = None,
        max_jobs: int | None = None,
        preview_only: bool = False,
    ) -> dict[str, Any]:
        target = (recipient_email if recipient_email is not None else str(self.mail_config.get("recipient_email") or "")).strip()
        fresher = self.mail_config.get("fresher_only", True) if fresher_only is None else bool(fresher_only)
        r_text = resume_text if resume_text is not None else str(self.mail_config.get("resume_text") or "")
        r_skills = skills if skills is not None else list(self.mail_config.get("skills") or [])
        limit = int(max_jobs if max_jobs is not None else (self.mail_config.get("max_jobs") or 10))

        mcp_srv = create_mail_mcp_server(self.ledger, self.legacy_path)
        tool_name = "preview_resume_mail_digest" if preview_only else "send_resume_mail_digest"
        args = {
            "recipient_email": target,
            "fresher_only": fresher,
            "resume_text": r_text,
            "skills": r_skills,
            "max_jobs": limit,
        }
        if not preview_only:
            args["preview_only"] = False
        try:
            raw_res = await mcp_srv.call_tool(tool_name, args)
            res = raw_res[1] if isinstance(raw_res, tuple) and len(raw_res) == 2 and isinstance(raw_res[1], dict) else (raw_res if isinstance(raw_res, dict) else None)
        except Exception:
            res = None
        if not isinstance(res, dict):
            res = await asyncio.to_thread(
                deliver_resume_mail_digest,
                self.ledger,
                self.legacy_path,
                recipient_email=target,
                fresher_only=fresher,
                resume_text=r_text,
                skills=r_skills,
                max_jobs=limit,
                preview_only=preview_only,
            )

        if not preview_only:
            now_dt = datetime.now(timezone.utc)
            mins = max(15, int(self.mail_config.get("interval_minutes") or 180))
            self.mail_config["last_sent_at"] = utc_now_iso()
            self.mail_config["last_status"] = res.get("status", "dry_run")
            self.mail_config["last_error"] = "" if res.get("status") != "error" else str(res.get("message") or "")
            self.mail_config["last_jobs_count"] = int(res.get("jobs_included") or 0)
            self.mail_config["next_send_at"] = (now_dt + timedelta(minutes=mins)).isoformat() if self.mail_config.get("enabled") else None
            save_mail_digest_config(self.ledger, self.mail_config, demo=self.demo)
            self.ledger.invalidate_cache()
        return res

    async def run_walkins_now(self, *, cities: list[str] | None = None) -> dict[str, Any]:
        if self._walkin_lock.locked():
            return {"status": "already_running", "autorun": self.status(), **get_legacy_walkins(self.legacy_path)}
        async with self._walkin_lock:
            from aaroh.multi_source_crawler import crawl_walkin_drives

            target_cities = cities or list(self.state.get("cities") or ["Bengaluru", "Hyderabad", "Pune"])
            mode = "fixture" if self.demo else "live"
            try:
                res = await asyncio.wait_for(
                    crawl_walkin_drives(self.ledger, legacy_path=self.legacy_path, cities=target_cities, mode=mode),
                    timeout=75.0,
                )
                self.state["walkin_last_status"] = res.get("status", "completed")
                self.state["walkin_last_summary"] = res
            except Exception as exc:
                res = {"status": "error", "walkins_found": 0, "upserted": 0, "error": type(exc).__name__}
                self.state["walkin_last_status"] = "error"
                self.state["walkin_last_summary"] = res
            now_dt = datetime.now(timezone.utc)
            w_mins = max(60, int(self.state.get("walkin_interval_minutes") or 360))
            self.state["walkin_last_run_at"] = utc_now_iso()
            self.state["walkin_next_run_at"] = (now_dt + timedelta(minutes=w_mins)).isoformat()
            save_autorun_state(self.ledger, self.state, demo=self.demo)
            invalidate_legacy_caches()
            self.ledger.invalidate_cache()
            if not self.demo and Path(self.ledger.db_path).resolve() == DEFAULT_DB_PATH.resolve():
                try:
                    from aaroh.legacy_actions import export_firebase_aaroh_snapshot
                    await asyncio.to_thread(export_firebase_aaroh_snapshot, self.ledger, self.legacy_path)
                except Exception:
                    pass
            walkins = get_legacy_walkins(self.legacy_path) if self.legacy_path.is_file() else {"items": [], "total": 0, "stats": {}}
            return {**res, "stats": walkins.get("stats", {}), "items": walkins.get("items", [])[:60], "autorun": self.status()}

    def set_enabled(self, enabled: bool) -> dict[str, Any]:
        if self.demo:
            self.state["enabled"] = False
            return self.status()
        self.state["enabled"] = bool(enabled)
        if enabled and not self.state.get("next_run_at"):
            mins = int(self.state.get("interval_minutes") or 180)
            self.state["next_run_at"] = (datetime.now(timezone.utc) + timedelta(minutes=mins)).isoformat()
        if enabled and not self.state.get("walkin_next_run_at"):
            w_mins = int(self.state.get("walkin_interval_minutes") or 360)
            self.state["walkin_next_run_at"] = (datetime.now(timezone.utc) + timedelta(minutes=w_mins)).isoformat()
        save_autorun_state(self.ledger, self.state, demo=self.demo)
        return self.status()

    def configure(
        self,
        *,
        interval_minutes: int | None = None,
        walkin_interval_minutes: int | None = None,
        cities: list[str] | None = None,
        include_legacy_scouts: bool | None = None,
    ) -> dict[str, Any]:
        if interval_minutes is not None:
            mins = max(15, min(720, int(interval_minutes)))
            self.state["interval_minutes"] = mins
            if self.state.get("enabled"):
                self.state["next_run_at"] = (datetime.now(timezone.utc) + timedelta(minutes=mins)).isoformat()
        if walkin_interval_minutes is not None:
            w_mins = max(60, min(1440, int(walkin_interval_minutes)))
            self.state["walkin_interval_minutes"] = w_mins
            if self.state.get("enabled"):
                self.state["walkin_next_run_at"] = (datetime.now(timezone.utc) + timedelta(minutes=w_mins)).isoformat()
        if cities is not None:
            clean = [c.strip() for c in cities if c.strip()][:8]
            if clean:
                self.state["cities"] = clean
        if include_legacy_scouts is not None:
            self.state["include_legacy_scouts"] = bool(include_legacy_scouts)
        save_autorun_state(self.ledger, self.state, demo=self.demo)
        return self.status()

    async def run_once(self, *, include_legacy: bool | None = None, cities: list[str] | None = None) -> dict[str, Any]:
        if self._lock.locked():
            return {"status": "already_running", **self.status()}
        async with self._lock:
            self.state["running"] = True
            self.state["last_status"] = "running"
            self.state["last_error"] = ""
            save_autorun_state(self.ledger, self.state, demo=self.demo)

            legacy_res: dict[str, Any] = {}
            v2_run: dict[str, Any] = {}
            sync_res: dict[str, Any] = {}
            try:
                use_legacy = (self.state.get("include_legacy_scouts", True) if include_legacy is None else include_legacy) and not self.demo
                target_cities = cities or list(self.state.get("cities") or ["Bengaluru", "Hyderabad"])

                saved_prof = self.ledger.get_profile()
                if not saved_prof and not self.demo:
                    try:
                        orig_prof, _ = build_original_aaroh_profile(extract_pdf=True)
                        saved_prof = self.ledger.save_profile(orig_prof)
                    except (OSError, ValueError):
                        pass

                if use_legacy and self.legacy_path.is_file():
                    try:
                        proc = await asyncio.create_subprocess_exec(
                            sys.executable,
                            "-c",
                            "import asyncio; from modules.scout_service import run_cycle; asyncio.run(run_cycle(force=True))",
                            cwd=str(ROOT),
                            stdout=asyncio.subprocess.DEVNULL,
                            stderr=asyncio.subprocess.DEVNULL,
                        )
                        try:
                            rc = await asyncio.wait_for(proc.wait(), timeout=120.0)
                            legacy_res = {"status": "completed" if rc == 0 else "partial", "returncode": rc}
                        except asyncio.TimeoutError:
                            proc.kill()
                            await proc.wait()
                            legacy_res = {"status": "partial", "error": "timeout_120s"}
                    except Exception as exc:
                        legacy_res = {"status": "partial", "error": f"{type(exc).__name__}: {exc}"}

                if self.state.get("include_v2_ats", True):
                    mode = RunMode.FIXTURE if self.demo else RunMode.LIVE
                    req = RunRequest(mode=mode, cities=target_cities, force_refresh=True)
                    rec = create_run_record(self.ledger, req)
                    v2_run = await execute_run(self.ledger, self.checkpointer, rec["run_id"], worker_id="autorun")

                crawl_res: dict[str, Any] = {"crawled_total": 0}
                if not self.demo:
                    try:
                        from aaroh.multi_source_crawler import crawl_all_sources
                        active_prof = ProfileInput(**saved_prof["profile"]) if saved_prof else ProfileInput(locations=target_cities)
                        crawl_res = await asyncio.wait_for(crawl_all_sources(self.ledger, active_prof, cities=target_cities), timeout=90.0)
                    except Exception as exc:
                        crawl_res = {"crawled_total": 0, "error": f"{type(exc).__name__}"}

                if not self.demo and self.legacy_path.is_file():
                    sync_res = await asyncio.to_thread(sync_legacy_workspace, self.ledger, self.legacy_path, jobs_limit=250)
                elif saved_prof:
                    await asyncio.to_thread(recompute_all_matches, self.ledger, ProfileInput(**saved_prof["profile"]), saved_prof["profile_version"])

                verify_res: dict[str, Any] = {"checked": 0, "verified_open": 0, "closed": 0}
                if not self.demo:
                    try:
                        from aaroh.post_verifier import reverify_oldest_postings
                        verify_res = await asyncio.wait_for(reverify_oldest_postings(self.ledger, limit=25), timeout=45.0)
                    except Exception as exc:
                        verify_res = {"checked": 0, "verified_open": 0, "closed": 0, "error": type(exc).__name__}

                if not self.demo and _is_due(self.state.get("walkin_next_run_at")):
                    try:
                        from aaroh.multi_source_crawler import crawl_walkin_drives
                        w_res = await asyncio.wait_for(crawl_walkin_drives(self.ledger, legacy_path=self.legacy_path, cities=target_cities, mode="live"), timeout=75.0)
                        w_mins = max(60, int(self.state.get("walkin_interval_minutes") or 360))
                        self.state["walkin_last_run_at"] = utc_now_iso()
                        self.state["walkin_next_run_at"] = (datetime.now(timezone.utc) + timedelta(minutes=w_mins)).isoformat() if self.state.get("enabled") else None
                        self.state["walkin_last_status"] = w_res.get("status", "completed")
                        self.state["walkin_last_summary"] = w_res
                    except Exception as exc:
                        self.state["walkin_last_status"] = "error"
                        self.state["walkin_last_summary"] = {"error": type(exc).__name__}

                invalidate_legacy_caches()
                self.ledger.invalidate_cache()
                if not self.demo and Path(self.ledger.db_path).resolve() == DEFAULT_DB_PATH.resolve():
                    try:
                        from aaroh.legacy_actions import export_firebase_aaroh_snapshot
                        await asyncio.to_thread(export_firebase_aaroh_snapshot, self.ledger, self.legacy_path)
                    except Exception:
                        pass

                tg_status = "skipped"
                if not self.demo and os.getenv("TG_BOT_TOKEN", "").strip() and os.getenv("TG_CHAT_ID", "").strip():
                    try:
                        from aaroh.legacy_bridge import send_telegram_digest
                        tg_res = await asyncio.wait_for(send_telegram_digest(self.ledger, self.legacy_path), timeout=15.0)
                        tg_status = str(tg_res.get("status") or "sent")
                    except Exception as exc:
                        tg_status = f"error:{type(exc).__name__}"

                ranked = await asyncio.to_thread(sort_ranked_jobs, self.ledger.list_jobs_with_details(), sort_by="similarity")
                fresher_jobs = [
                    j for j in ranked
                    if j.get("active") and (j.get("breakdown") or {}).get("fresher_fit") != "experienced_only"
                ]
                high_sim = [j for j in fresher_jobs if float((j.get("breakdown") or {}).get("similarity_score") or 0.0) >= 25.0]
                top_preview = [
                    {
                        "job_id": j["job_id"],
                        "title": j["title"],
                        "company": j["company"],
                        "location": j["location"],
                        "similarity": (j.get("breakdown") or {}).get("similarity_score", 0.0),
                        "score": j.get("match_score", 0),
                    }
                    for j in fresher_jobs[:5]
                ]
                self.state["last_status"] = "completed"
                self.state["last_summary"] = {
                    "legacy_status": legacy_res.get("status", "skipped"),
                    "v2_run_id": v2_run.get("run_id"),
                    "v2_status": v2_run.get("status", "skipped"),
                    "crawled_total": crawl_res.get("crawled_total", 0),
                    "synced_jobs": (sync_res.get("legacy_import") or {}).get("committed_jobs", 0),
                    "verified_checked": verify_res.get("checked", 0),
                    "verified_open": verify_res.get("verified_open", 0),
                    "verified_closed": verify_res.get("closed", 0),
                    "telegram_status": tg_status,
                    "fresher_total": len(fresher_jobs),
                    "high_similarity_count": len(high_sim),
                    "top_matches": top_preview,
                }
            except Exception as exc:
                logger.warning("Auto-run cycle error: %s", exc)
                self.state["last_status"] = "error"
                self.state["last_error"] = str(exc)[:240]
            finally:
                now = datetime.now(timezone.utc)
                mins = max(15, int(self.state.get("interval_minutes") or 60))
                self.state["running"] = False
                self.state["last_run_at"] = utc_now_iso()
                self.state["next_run_at"] = (now + timedelta(minutes=mins)).isoformat() if self.state.get("enabled") else None
                save_autorun_state(self.ledger, self.state, demo=self.demo)
            return self.status()


async def autorun_background_loop(supervisor: AutoRunSupervisor) -> None:
    """Run scheduled discovery, continuous post verification, 6h walk-ins, and IST/interval Mail+Telegram digests."""
    await asyncio.sleep(10)
    sent_ist_slots: dict[str, str] = {}
    while True:
        try:
            st = supervisor.status()
            if st.get("enabled") and not st.get("busy"):
                if _is_due(st.get("next_run_at")):
                    await supervisor.run_once()
                elif not st.get("walkin_busy") and _is_due(st.get("walkin_next_run_at")):
                    await supervisor.run_walkins_now()
            mail_cfg = supervisor.mail_config
            if mail_cfg.get("enabled") and _is_due(mail_cfg.get("next_send_at")):
                await supervisor.send_mail_digest_now()
            if not supervisor.demo and os.getenv("DRY_RUN", "true").strip().lower() == "false":
                ist_now = datetime.now(timezone(timedelta(hours=5, minutes=30)))
                day_key = ist_now.strftime("%Y-%m-%d")
                for slot, hr in (("morning_6am", 6), ("evening_5pm", 17)):
                    if ist_now.hour == hr and ist_now.minute < 15 and sent_ist_slots.get(slot) != day_key:
                        sent_ist_slots[slot] = day_key
                        if mail_cfg.get("recipient_email") or os.getenv("GMAIL_SMTP_USER"):
                            await supervisor.send_mail_digest_now()
                        if os.getenv("TG_BOT_TOKEN") and os.getenv("TG_CHAT_ID"):
                            from aaroh.legacy_bridge import send_telegram_digest
                            await send_telegram_digest(supervisor.ledger, supervisor.legacy_path)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Auto-run loop tick error: %s", type(exc).__name__)
        await asyncio.sleep(25)
