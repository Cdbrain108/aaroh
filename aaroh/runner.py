"""Local/VM worker and scheduler runner sharing the single SQLite ledger."""
from __future__ import annotations

import argparse
import asyncio
import os
import signal
import socket
import sys

from aaroh.checkpointer import SqliteCheckpointSaver
from aaroh.fixtures import SYNTHETIC_DEMO_PROFILE
from aaroh.graph import create_run_record, execute_run, resume_run
from aaroh.legacy_bridge import load_env_safely
from aaroh.models import RunMode, RunRequest
from aaroh.storage import AarohLedger, DEFAULT_DB_PATH
from aaroh.workbook import write_workbook_atomic


async def run_worker_once(
    ledger: AarohLedger,
    checkpointer: SqliteCheckpointSaver,
    *,
    mode: RunMode = RunMode.FIXTURE,
    cities: list[str] | None = None,
    enqueue_if_idle: bool = True,
) -> dict:
    worker_id = f"{socket.gethostname()}:{os.getpid()}"
    claimed = ledger.claim_next_run(worker_id)
    if not claimed and enqueue_if_idle:
        if not ledger.get_profile():
            if mode == RunMode.FIXTURE:
                ledger.save_profile(SYNTHETIC_DEMO_PROFILE)
            else:
                return {"status": "idle", "reason": "No profile saved yet."}
        queued = create_run_record(
            ledger,
            RunRequest(mode=mode, cities=cities or ["Bengaluru"]),
        )
        claimed = ledger.claim_next_run(worker_id) or queued

    if not claimed:
        return {"status": "idle"}
    return await execute_run(ledger, checkpointer, claimed["run_id"], worker_id=worker_id)


async def run_worker_daemon(
    ledger: AarohLedger,
    checkpointer: SqliteCheckpointSaver,
    *,
    mode: RunMode,
    poll_seconds: int = 30,
    interval_hours: float = 8.0,
) -> None:
    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except NotImplementedError:
            pass

    worker_id = f"{socket.gethostname()}:{os.getpid()}"
    while not stop_event.is_set():
        claimed = ledger.claim_next_run(worker_id)
        if claimed:
            await execute_run(ledger, checkpointer, claimed["run_id"], worker_id=worker_id)
        else:
            runs = ledger.list_runs(limit=1)
            due = True
            if runs and runs[0].get("next_due_at"):
                from datetime import datetime, timezone
                try:
                    due_dt = datetime.fromisoformat(runs[0]["next_due_at"].replace("Z", "+00:00"))
                    due = datetime.now(timezone.utc) >= due_dt
                except ValueError:
                    due = True
            if due and ledger.get_profile():
                await run_worker_once(ledger, checkpointer, mode=mode, enqueue_if_idle=True)
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=poll_seconds)
        except asyncio.TimeoutError:
            continue


def main(argv: list[str] | None = None) -> int:
    load_env_safely()
    parser = argparse.ArgumentParser(description="Aaroh worker & scheduler")
    parser.add_argument("--db", default=os.getenv("AAROH_DB_PATH") or str(DEFAULT_DB_PATH))
    parser.add_argument("--mode", choices=["fixture", "live", "ats_only"], default="fixture")
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--daemon", action="store_true")
    parser.add_argument("--resume", default="")
    parser.add_argument("--export-xlsx", default="")
    parser.add_argument("--city", action="append", default=[])
    args = parser.parse_args(argv)

    ledger = AarohLedger(args.db)
    checkpointer = SqliteCheckpointSaver(args.db)
    try:
        if args.resume:
            res = asyncio.run(resume_run(ledger, checkpointer, args.resume))
            print(res.get("status"), res.get("run_id"))
        elif args.daemon:
            asyncio.run(run_worker_daemon(ledger, checkpointer, mode=RunMode(args.mode)))
        else:
            res = asyncio.run(
                run_worker_once(
                    ledger,
                    checkpointer,
                    mode=RunMode(args.mode),
                    cities=args.city or ["Bengaluru"],
                )
            )
            print(res.get("status"), res.get("run_id", ""))
        if args.export_xlsx:
            out = write_workbook_atomic(ledger, args.export_xlsx)
            print(f"Exported workbook to {out}")
    finally:
        checkpointer.close()
        ledger.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
