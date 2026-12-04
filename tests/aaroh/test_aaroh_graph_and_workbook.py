"""Tests for full LangGraph checkpointed workflow, runner CLI, Excel 7-sheet export, and migration previews."""
from __future__ import annotations

import asyncio
import sqlite3
from pathlib import Path

import openpyxl

from aaroh.checkpointer import SqliteCheckpointSaver
from aaroh.fixtures import SYNTHETIC_DEMO_PROFILE
from aaroh.graph import create_run_record, execute_run, resume_run
from aaroh.models import NormalizedPosting, RunMode, RunRequest, TrackerStatus
from aaroh.runner import main as runner_main
from aaroh.storage import AarohLedger
from aaroh.workbook import (
    commit_workbook_import,
    export_csv_text,
    preview_legacy_sqlite_import,
    preview_workbook_import,
    write_workbook_atomic,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def test_langgraph_fixture_run_calls_two_mcp_servers_and_checkpoints(tmp_path):
    db_file = tmp_path / "aaroh_test.sqlite"
    ledger = AarohLedger(db_file)
    cp = SqliteCheckpointSaver(str(db_file))
    ledger.save_profile(SYNTHETIC_DEMO_PROFILE)

    async def _run():
        run = create_run_record(
            ledger,
            RunRequest(mode=RunMode.FIXTURE, cities=["Bengaluru"], enable_firecrawl_fallback=True, idempotency_key="demo-key-1"),
        )
        run_dup = create_run_record(ledger, RunRequest(mode=RunMode.FIXTURE, cities=["Bengaluru"], idempotency_key="demo-key-1"))
        assert run_dup["run_id"] == run["run_id"]

        completed = await execute_run(ledger, cp, run["run_id"], worker_id="test-worker")
        assert completed["status"] == "completed"
        providers = completed["summary"]["providers_used"]
        assert "fixture-tavily" in providers
        assert "aaroh-ats" in providers

        saved_cp = await cp.aget_tuple({"configurable": {"thread_id": run["run_id"]}})
        assert saved_cp is not None
        assert saved_cp.checkpoint["channel_values"]["run_id"] == run["run_id"]

        # Cancel path
        run_c = create_run_record(ledger, RunRequest(mode=RunMode.FIXTURE, cities=["Bengaluru"]))
        ledger.request_cancel_run(run_c["run_id"])
        res_c = await execute_run(ledger, cp, run_c["run_id"], worker_id="test-worker")
        assert res_c["status"] == "cancelled"

        # Resume path on existing completed checkpoint
        res_r = await resume_run(ledger, cp, run["run_id"])
        assert res_r["status"] == "completed"

    try:
        asyncio.run(_run())

        jobs = ledger.list_jobs_with_details()
        eligs = {j["match_eligibility"] for j in jobs}
        assert {"eligible", "review_needed", "ineligible"}.issubset(eligs)

        contacts = ledger.list_contacts()
        assert any(c["channel_value"] == "careers@aster.example" and c["provenance"] == "employer_published" for c in contacts)

        eligible_job = next(j for j in jobs if j["match_eligibility"] == "eligible")
        ledger.set_tracker_status(eligible_job["job_id"], TrackerStatus.SHORTLISTED, note="Ready to apply")

        # Also verify spreadsheet formula neutralization in Excel & CSV
        ledger.upsert_jobs_direct([
            NormalizedPosting(
                job_id="formula-test-1", source_id="portal:example.org", company_id="co-f",
                company="Example", title="=1+1", location="Bengaluru",
                official_apply_url="https://example.org/jobs/1", imported=True,
            )
        ])

        xlsx_path = tmp_path / "shortlist.xlsx"
        write_workbook_atomic(ledger, xlsx_path)
        wb = openpyxl.load_workbook(xlsx_path, data_only=False)
        assert wb.sheetnames == ["Start", "Companies", "Jobs", "Evidence", "Contacts", "Runs", "Tracker"]
        assert wb["Jobs"].cell(5, 1).value is not None
        assert wb["Tracker"].cell(5, 2).value == "shortlisted"
        job_titles = [wb["Jobs"].cell(r, 4).value for r in range(5, wb["Jobs"].max_row + 1)]
        assert "'=1+1" in job_titles
        for sname in wb.sheetnames:
            ws = wb[sname]
            for row in ws.iter_rows(values_only=True):
                joined = " ".join(str(v or "") for v in row)
                assert "Aarav Sharma" not in joined
                assert "B.Tech AI & Data Science" not in joined

        csv_text = export_csv_text(ledger)
        assert csv_text.startswith("\ufeffjob_id,rank,title")
        assert "'=1+1" in csv_text
        assert "Aarav Sharma" not in csv_text
    finally:
        cp.close()
        ledger.close()


def test_runner_cli_once_and_workbook_export(tmp_path):
    db_file = tmp_path / "runner.sqlite"
    xlsx_out = tmp_path / "runner.xlsx"
    rc = runner_main(["--db", str(db_file), "--mode", "fixture", "--once", "--export-xlsx", str(xlsx_out)])
    assert rc == 0
    assert xlsx_out.is_file()


def test_workbook_import_preview_preserves_applied_conflicts_and_legacy_sqlite_preview(tmp_path):
    ledger = AarohLedger(":memory:")
    tpl_bytes = (FIXTURES / "Aaroh-workspace-template.xlsx").read_bytes()
    preview = preview_workbook_import(ledger, tpl_bytes)
    assert preview["summary"]["jobs_accepted"] >= 1
    assert preview["summary"]["companies_accepted"] >= 1
    commit_res = commit_workbook_import(ledger, preview)
    assert commit_res["committed"] is True
    assert commit_res["committed_jobs"] >= 1

    ledger.set_tracker_status("demo-job-01", TrackerStatus.APPLIED, note="Already applied")
    preview2 = preview_workbook_import(ledger, tpl_bytes)
    assert len(preview2["conflicts"]) >= 1
    commit_workbook_import(ledger, preview2)
    assert ledger.get_job_detail("demo-job-01")["tracker_status"] == "applied"

    legacy_db = tmp_path / "legacy.sqlite"
    conn = sqlite3.connect(legacy_db)
    conn.execute(
        """
        CREATE TABLE jobs_ledger (
            id INTEGER PRIMARY KEY, job_id TEXT, title TEXT, company TEXT, location TEXT,
            job_url TEXT, portal TEXT, status TEXT, decision_status TEXT,
            application_status TEXT, posted_at TEXT, description TEXT
        )
        """
    )
    conn.execute(
        "INSERT INTO jobs_ledger VALUES (1, 'leg-1', 'AI Engineer', 'ExampleCo', 'Bengaluru', 'https://example.org/jobs/1', 'Greenhouse', 'APPLIED_SUCCESSFULLY', 'APPLIED', 'APPLIED_CONFIRMED', '2026-12-01', 'Python FastAPI')"
    )
    conn.commit()
    conn.close()

    leg_prev = preview_legacy_sqlite_import(ledger, legacy_db)
    assert leg_prev["summary"]["jobs_accepted"] == 1
    assert leg_prev["tracker_updates"][0]["status"] == "applied"
    ledger.close()
