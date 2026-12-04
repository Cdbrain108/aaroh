"""Excel 7-sheet export, formula-safe CSV export, and previewable workbook/SQLite import."""
from __future__ import annotations

import csv
import io
import os
import sqlite3
import tempfile
import uuid
from pathlib import Path
from typing import Any

import openpyxl
from openpyxl.styles import Font, PatternFill

from aaroh.ats_adapters import extract_experience_bounds, normalize_work_mode
from aaroh.matching import sort_ranked_jobs
from aaroh.models import (
    ApplyUrlVerificationStatus,
    CompanyLead,
    ContactChannel,
    ListingVerificationStatus,
    NormalizedPosting,
    TrackerStatus,
    utc_now_iso,
)
from aaroh.safety import (
    canonicalize_url,
    extract_registrable_domain,
    is_public_http_url,
    neutralize_spreadsheet_cell,
    stable_hash,
)
from aaroh.storage import AarohLedger

STATUS_MAP = {
    "new": "new",
    "discovered": "new",
    "shortlisted": "shortlisted",
    "ready_to_apply": "shortlisted",
    "approved": "shortlisted",
    "applied": "applied",
    "applied_successfully": "applied",
    "applied_confirmed": "applied",
    "confirmed_submitted": "applied",
    "user_applied": "applied",
    "skipped": "skipped",
    "dismissed": "skipped",
    "rejected": "skipped",
    "rejected_by_user": "skipped",
    "skipped_low_odds": "skipped",
    "self_reported": "applied",
    "needs_input": "shortlisted",
    "staged": "shortlisted",
    "queued": "shortlisted",
}


def _safe_cell(val: Any) -> Any:
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        return val
    return neutralize_spreadsheet_cell(val)


def _style_sheet(ws: Any, title: str, subtitle: str, headers: list[str]) -> None:
    ws["A1"] = title
    ws["A1"].font = Font(bold=True, size=13)
    ws["A2"] = subtitle
    ws["A2"].font = Font(italic=True, size=10, color="555555")
    header_fill = PatternFill(start_color="E9EFEA", end_color="E9EFEA", fill_type="solid")
    for idx, col_name in enumerate(headers, start=1):
        cell = ws.cell(row=4, column=idx, value=col_name)
        cell.font = Font(bold=True)
        cell.fill = header_fill


def build_workbook(ledger: AarohLedger) -> openpyxl.Workbook:
    """Create the 7-sheet Aaroh Excel workbook from committed SQLite ledger state."""
    wb = openpyxl.Workbook()
    ws_start = wb.active
    ws_start.title = "Start"
    _style_sheet(
        ws_start,
        "Aaroh  /  Start",
        "Generated from committed SQLite ledger. Raw résumé text and secrets are omitted.",
        ["Sheet", "What it contains"],
    )
    sheet_map = [
        ("Companies", "Track verified employer domains and approved career sources."),
        ("Jobs", "Review rank, eligibility, evidence, unknowns, and official apply route."),
        ("Evidence", "Keep separate observations when multiple sources describe one role."),
        ("Contacts", "Track published role or company contact channels with provenance."),
        ("Runs", "Track complete or partial refresh outcomes and next due UTC."),
        ("Tracker", "Keep your application choices independent of listing availability."),
    ]
    for r_idx, (name, desc) in enumerate(sheet_map, start=5):
        ws_start.cell(row=r_idx, column=1, value=name)
        ws_start.cell(row=r_idx, column=2, value=desc)

    # Companies
    ws_co = wb.create_sheet("Companies")
    _style_sheet(
        ws_co,
        "Aaroh  /  Companies",
        "Verified employer domains and approved career sources.",
        ["Company ID", "Company", "Domain", "City tags", "Career URL", "Origin", "Source URL", "Verified at UTC", "Source status"],
    )
    for idx, c in enumerate(ledger.list_companies(), start=5):
        row = [
            c["company_id"], c["name"], c["domain"], ", ".join(c["city_tags"]),
            c["careers_url"], c["origin"], c["source_url"], c["verified_at"] or "", c["status"],
        ]
        for col_i, val in enumerate(row, start=1):
            ws_co.cell(row=idx, column=col_i, value=_safe_cell(val))

    # Jobs & Evidence
    ranked = sort_ranked_jobs(ledger.list_jobs_with_details())
    ws_jobs = wb.create_sheet("Jobs")
    _style_sheet(
        ws_jobs,
        "Aaroh  /  Jobs",
        "Review rank, eligibility, fit score, unknowns, and official application route.",
        [
            "Job ID", "Rank", "Company ID", "Role", "City", "Work mode", "Eligibility",
            "Fit / 100", "Availability", "Checked at UTC", "Why it fits", "Unknowns", "Official apply URL",
        ],
    )
    ws_ev = wb.create_sheet("Evidence")
    _style_sheet(
        ws_ev,
        "Aaroh  /  Evidence",
        "Separate observations when multiple sources describe one role.",
        ["Evidence ID", "Job ID", "Run ID", "Source type", "Source URL", "Checked at UTC", "Snapshot completeness", "Evidence field", "Observed statement"],
    )
    ev_row_idx = 5
    tracker_rows: list[list[Any]] = []

    for rank, job in enumerate(ranked, start=1):
        bd = job.get("breakdown") or {}
        why = ", ".join(bd.get("matched_skills", [])[:5]) or bd.get("explanation", "")
        unknowns = "; ".join(bd.get("unknowns", []))
        row = [
            job["job_id"], rank, job["company_id"], job["title"], job["location"],
            job["work_mode"], job.get("match_eligibility") or bd.get("eligibility") or "review_needed",
            job.get("match_score") if job.get("match_score") is not None else 0,
            job["listing_verification"], job["last_checked_at"], why, unknowns, job["official_apply_url"],
        ]
        for col_i, val in enumerate(row, start=1):
            ws_jobs.cell(row=rank + 4, column=col_i, value=_safe_cell(val))

        detail = ledger.get_job_detail(job["job_id"])
        for obs in (detail or {}).get("observations", []):
            quotes = obs.get("quotes") or [{"field": "listing", "statement": f"Observed at {obs['source_url']}"}]
            for q_idx, q in enumerate(quotes[:3]):
                ev_row = [
                    f"{obs['observation_id']}-{q_idx}",
                    job["job_id"], obs["run_id"], obs["source_type"], obs["source_url"],
                    obs["checked_at"], obs["snapshot_completeness"],
                    q.get("field", "evidence"), q.get("statement", ""),
                ]
                for col_i, val in enumerate(ev_row, start=1):
                    ws_ev.cell(row=ev_row_idx, column=col_i, value=_safe_cell(val))
                ev_row_idx += 1

        if job.get("tracker_status") and (job["tracker_status"] != "new" or job.get("tracker_note")):
            tracker_rows.append([
                job["job_id"], job["tracker_status"], job.get("tracker_updated_at") or job["updated_at"],
                "Candidate", job.get("tracker_note") or "",
            ])

    # Contacts
    ws_ct = wb.create_sheet("Contacts")
    _style_sheet(
        ws_ct,
        "Aaroh  /  Contacts",
        "Published hiring channels with explicit provenance.",
        ["Contact ID", "Company ID", "Job ID (optional)", "Channel type", "Channel value", "Provenance", "Source URL", "Checked at UTC", "Status"],
    )
    for idx, ct in enumerate(ledger.list_contacts(), start=5):
        c_row = [
            ct["contact_id"], ct["company_id"], ct["job_id"] or "", ct["channel_type"],
            ct["channel_value"], ct["provenance"], ct["source_url"], ct["checked_at"], ct["status"],
        ]
        for col_i, val in enumerate(c_row, start=1):
            ws_ct.cell(row=idx, column=col_i, value=_safe_cell(val))

    # Runs
    ws_runs = wb.create_sheet("Runs")
    _style_sheet(
        ws_runs,
        "Aaroh  /  Runs",
        "Complete or partial refresh history and next scheduled due time.",
        ["Run ID", "City", "Mode", "Started at UTC", "Finished at UTC", "Providers", "Run outcome", "Companies checked", "Verified open", "Next due UTC", "Notes"],
    )
    for idx, run in enumerate(ledger.list_runs(limit=50), start=5):
        spec = run.get("spec") or {}
        summ = run.get("summary") or {}
        r_row = [
            run["run_id"], ", ".join(spec.get("cities", [])), run["mode"], run["started_at"],
            run["finished_at"] or "", "; ".join(summ.get("providers_used", [])), run["status"],
            summ.get("companies_checked", 0), summ.get("verified_open", 0),
            run["next_due_at"] or "", summ.get("notes", run.get("error") or ""),
        ]
        for col_i, val in enumerate(r_row, start=1):
            ws_runs.cell(row=idx, column=col_i, value=_safe_cell(val))

    # Tracker
    ws_trk = wb.create_sheet("Tracker")
    _style_sheet(
        ws_trk,
        "Aaroh  /  Tracker",
        "Keep application choices independent of listing availability.",
        ["Job ID", "Candidate status", "Updated at UTC", "Recorded by", "Private note"],
    )
    for trk_row_idx, t_row in enumerate(tracker_rows, start=5):
        for col_i, val in enumerate(t_row, start=1):
            ws_trk.cell(row=trk_row_idx, column=col_i, value=_safe_cell(val))

    return wb


def export_workbook_bytes(ledger: AarohLedger) -> bytes:
    wb = build_workbook(ledger)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def write_workbook_atomic(ledger: AarohLedger, target_path: str | Path) -> Path:
    dest = Path(target_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    data = export_workbook_bytes(ledger)
    fd, tmp_name = tempfile.mkstemp(prefix=".aaroh_wb_", suffix=".xlsx", dir=str(dest.parent))
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        Path(tmp_name).replace(dest)
    except Exception:
        Path(tmp_name).unlink(missing_ok=True)
        raise
    return dest


def export_csv_text(ledger: AarohLedger) -> str:
    """Export ranked jobs as formula-safe UTF-8 CSV omitting résumé text."""
    ranked = sort_ranked_jobs(ledger.list_jobs_with_details())
    headers = [
        "job_id", "rank", "title", "company", "location", "work_mode", "eligibility",
        "score", "listing_verification", "apply_url_verification", "tracker_status",
        "matched_skills", "unknowns", "posted_at", "official_apply_url",
    ]
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(headers)
    for idx, job in enumerate(ranked, start=1):
        bd = job.get("breakdown") or {}
        row = [
            job["job_id"], idx, job["title"], job["company"], job["location"], job["work_mode"],
            job.get("match_eligibility") or bd.get("eligibility") or "review_needed",
            job.get("match_score") if job.get("match_score") is not None else 0,
            job["listing_verification"], job["apply_url_verification"], job["tracker_status"],
            "; ".join(bd.get("matched_skills", [])), "; ".join(bd.get("unknowns", [])),
            job["posted_at"] or "", job["official_apply_url"],
        ]
        writer.writerow([neutralize_spreadsheet_cell(v) for v in row])
    return "\ufeff" + buf.getvalue()


def _normalize_status(raw: str | None) -> str:
    key = (raw or "new").strip().lower().replace(" ", "_")
    return STATUS_MAP.get(key, "new")


def _sheet_rows(ws: Any) -> tuple[list[str], list[dict[str, Any]]]:
    header_row = None
    headers: list[str] = []
    for r in range(1, min(ws.max_row + 1, 15)):
        vals = [str(ws.cell(r, c).value or "").strip() for c in range(1, ws.max_column + 1)]
        if sum(1 for v in vals if v) >= 2 and any(k in "|".join(vals).lower() for k in ("id", "company", "role", "title", "status", "url")):
            header_row = r
            headers = vals
            break
    if header_row is None:
        return [], []
    records: list[dict[str, Any]] = []
    for r in range(header_row + 1, ws.max_row + 1):
        row_vals = [ws.cell(r, c).value for c in range(1, len(headers) + 1)]
        if not any(v is not None and str(v).strip() for v in row_vals):
            continue
        rec = {headers[i]: row_vals[i] for i in range(len(headers)) if headers[i]}
        rec["_row"] = r
        records.append(rec)
    return headers, records


def preview_workbook_import(ledger: AarohLedger, raw_bytes: bytes) -> dict[str, Any]:
    """Read-only preview of an Excel workbook before committing any rows."""
    fingerprint = stable_hash(raw_bytes.hex()[:20000], 24)
    wb = openpyxl.load_workbook(io.BytesIO(raw_bytes), data_only=True)
    existing_jobs = {j["job_id"]: j for j in ledger.list_jobs_with_details()}

    companies_accepted: list[dict[str, Any]] = []
    jobs_accepted: list[dict[str, Any]] = []
    tracker_updates: list[dict[str, Any]] = []
    rejects: list[dict[str, Any]] = []
    conflicts: list[dict[str, Any]] = []

    if "Companies" in wb.sheetnames:
        _, rows = _sheet_rows(wb["Companies"])
        for r in rows:
            domain = extract_registrable_domain(str(r.get("Domain") or r.get("Career URL") or ""))
            name = str(r.get("Company") or "").strip()
            if not domain or not name:
                rejects.append({"sheet": "Companies", "row": r["_row"], "reason": "Missing company name or domain"})
                continue
            companies_accepted.append({
                "company_id": str(r.get("Company ID") or f"co-{stable_hash(domain, 10)}"),
                "name": name,
                "domain": domain,
                "careers_url": str(r.get("Career URL") or ""),
                "city_tags": [x.strip() for x in str(r.get("City tags") or "").split(",") if x.strip()],
                "origin": "workbook_import",
                "source_url": str(r.get("Source URL") or r.get("Career URL") or ""),
            })

    if "Jobs" in wb.sheetnames:
        _, rows = _sheet_rows(wb["Jobs"])
        for r in rows:
            url = str(r.get("Official apply URL") or r.get("Apply URL") or "").strip()
            title = str(r.get("Role") or r.get("Title") or "").strip()
            if not title or not is_public_http_url(url):
                rejects.append({"sheet": "Jobs", "row": r["_row"], "reason": "Invalid title or non-public apply URL"})
                continue
            jid = str(r.get("Job ID") or f"import:{stable_hash(canonicalize_url(url), 16)}")
            jobs_accepted.append({
                "job_id": jid,
                "company_id": str(r.get("Company ID") or f"co-{stable_hash(extract_registrable_domain(url), 10)}"),
                "company": extract_registrable_domain(url),
                "title": title,
                "location": str(r.get("City") or ""),
                "work_mode": str(r.get("Work mode") or "unknown").lower(),
                "official_apply_url": url,
                "source_url": canonicalize_url(url),
            })

    if "Tracker" in wb.sheetnames:
        _, rows = _sheet_rows(wb["Tracker"])
        for r in rows:
            jid = str(r.get("Job ID") or "").strip()
            status = _normalize_status(str(r.get("Candidate status") or "new"))
            if not jid:
                rejects.append({"sheet": "Tracker", "row": r["_row"], "reason": "Missing Job ID"})
                continue
            existing = existing_jobs.get(jid)
            if existing and existing["tracker_status"] in {"applied", "skipped"} and status != existing["tracker_status"]:
                conflicts.append({
                    "sheet": "Tracker",
                    "row": r["_row"],
                    "job_id": jid,
                    "existing_status": existing["tracker_status"],
                    "incoming_status": status,
                    "resolution": f"Preserving existing '{existing['tracker_status']}' status conservatively",
                })
                continue
            tracker_updates.append({
                "job_id": jid,
                "status": status,
                "note": str(r.get("Private note") or ""),
                "recorded_by": str(r.get("Recorded by") or "WorkbookImport"),
                "updated_at": str(r.get("Updated at UTC") or utc_now_iso()),
            })

    return {
        "source_kind": "excel_workbook",
        "fingerprint": fingerprint,
        "sheets_found": wb.sheetnames,
        "summary": {
            "companies_accepted": len(companies_accepted),
            "jobs_accepted": len(jobs_accepted),
            "tracker_updates": len(tracker_updates),
            "conflicts": len(conflicts),
            "rejects": len(rejects),
        },
        "companies": companies_accepted,
        "jobs": jobs_accepted,
        "tracker_updates": tracker_updates,
        "conflicts": conflicts,
        "rejects": rejects,
    }


def commit_workbook_import(ledger: AarohLedger, preview: dict[str, Any]) -> dict[str, Any]:
    """Transactionally commit a reviewed workbook preview; imported jobs enter as unverified_lead."""
    company_leads = [CompanyLead(**c, status="lead") for c in preview.get("companies", [])]
    if company_leads:
        ledger.upsert_companies_batch(company_leads)

    postings: list[NormalizedPosting] = []
    for j in preview.get("jobs", []):
        wm = j["work_mode"] if j["work_mode"] in {"remote", "hybrid", "onsite"} else "unknown"
        rs = j.get("remote_scope") if j.get("remote_scope") in {"india", "worldwide", "unknown"} else "unknown"
        postings.append(
            NormalizedPosting(
                job_id=j["job_id"],
                source_id="import:workbook",
                company_id=j["company_id"],
                company=j["company"],
                company_domain=extract_registrable_domain(j["official_apply_url"]),
                title=j["title"],
                location=j["location"],
                work_mode=wm,  # type: ignore[arg-type]
                remote_scope=rs,  # type: ignore[arg-type]
                experience_min_years=j.get("experience_min_years"),
                experience_max_years=j.get("experience_max_years"),
                experience_raw=str(j.get("experience_raw") or ""),
                description=str(j.get("description") or ""),
                official_apply_url=j["official_apply_url"],
                source_url=j["source_url"],
                posted_at=j.get("posted_at"),
                posted_at_precision="exact" if j.get("posted_at") else "unknown",
                listing_verification=ListingVerificationStatus.UNVERIFIED_LEAD,
                apply_url_verification=ApplyUrlVerificationStatus.UNVERIFIED,
                snapshot_completeness="lead_only",
                imported=True,
            )
        )
    if postings:
        ledger.upsert_jobs_direct(postings)

    applied_statuses = ledger.set_tracker_statuses_batch(preview.get("tracker_updates", []))

    batch_id = f"imp-{uuid.uuid4().hex[:10]}"
    ledger.record_import_batch(
        batch_id,
        preview.get("source_kind", "excel_workbook"),
        preview.get("fingerprint", ""),
        {**preview.get("summary", {}), "committed_statuses": applied_statuses},
        preview.get("conflicts", []),
    )
    return {"batch_id": batch_id, "committed": True, "committed_jobs": len(postings), "committed_statuses": applied_statuses}


def preview_legacy_sqlite_import(ledger: AarohLedger, sqlite_path: str | Path, *, limit: int = 200) -> dict[str, Any]:
    """Read-only preview of legacy Job_MCP jobs_ledger.sqlite without modifying the source DB."""
    safe_limit = max(1, min(int(limit), 500))
    src = Path(sqlite_path).resolve()
    if not src.is_file():
        raise FileNotFoundError(f"Legacy SQLite file not found: {src}")
    uri = src.as_uri() + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=10.0)
    conn.row_factory = sqlite3.Row
    try:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "jobs_ledger" not in tables:
            raise ValueError("Source SQLite database does not contain a jobs_ledger table.")
        cols = {r[1] for r in conn.execute("PRAGMA table_info(jobs_ledger)")}
        if not {"job_id", "title", "company", "job_url"} <= cols:
            raise ValueError("Source jobs_ledger table lacks required columns.")
        total_jobs = conn.execute("SELECT COUNT(*) FROM jobs_ledger").fetchone()[0]
        c = lambda name, default="": f"COALESCE({name}, '{default}')" if name in cols else f"'{default}'"
        optional_cols = [
            col if col in cols else f"'' AS {col}"
            for col in ("remote_type", "track", "eligibility_status", "selection_score", "experience_range_raw")
        ]
        remote_india_sql = " OR lower(COALESCE(remote_type, '')) = 'remote_india'" if "remote_type" in cols else ""
        order_terms = [
            f"CASE WHEN {c('status')} LIKE 'APPLIED%' OR {c('application_status')} IN ('APPLIED_CONFIRMED','CONFIRMED_SUBMITTED','SELF_REPORTED') OR {c('decision_status')} IN ('APPLIED','APPROVED') THEN 0 ELSE 1 END",
        ]
        if "eligibility_status" in cols:
            order_terms.append(
                "CASE WHEN UPPER(COALESCE(eligibility_status, '')) = 'ELIGIBLE' THEN 0 "
                "WHEN UPPER(COALESCE(eligibility_status, '')) = 'INELIGIBLE' THEN 2 ELSE 1 END"
            )
        order_terms.append(
            f"CASE WHEN lower({c('title')}) NOT LIKE '%senior%' AND lower({c('title')}) NOT LIKE '%staff%' AND lower({c('title')}) NOT LIKE '%principal%' AND lower({c('title')}) NOT LIKE '%lead%' AND lower({c('title')}) NOT LIKE '%director%' AND lower({c('title')}) NOT LIKE '%architect%' THEN 0 ELSE 1 END"
        )
        order_terms.append(
            f"CASE WHEN (lower({c('location')}) LIKE '%india%' OR lower({c('location')}) LIKE '%bengaluru%' OR lower({c('location')}) LIKE '%bangalore%' OR lower({c('location')}) LIKE '%hyderabad%' OR lower({c('location')}) LIKE '%pune%' OR lower({c('location')}) LIKE '%delhi%' OR lower({c('location')}) LIKE '%noida%' OR lower({c('location')}) LIKE '%gurgaon%' OR lower({c('location')}) LIKE '%chennai%' OR lower({c('location')}) LIKE '%mumbai%'{remote_india_sql}) THEN 0 ELSE 1 END"
        )
        order_terms.append(f"CASE WHEN length({c('description')}) >= 200 THEN 0 ELSE 1 END")
        if "selection_score" in cols:
            order_terms.append("COALESCE(selection_score, 0) DESC")
        order_terms.append("id DESC" if "id" in cols else "rowid DESC")
        rows = conn.execute(
            f"""
            SELECT job_id, title, company, {c('location')} AS location, job_url, {c('portal')} AS portal,
                   {c('status')} AS status, {c('decision_status')} AS decision_status,
                   {c('application_status')} AS application_status, posted_at,
                   {c('description')} AS description, {', '.join(optional_cols)}
            FROM jobs_ledger
            ORDER BY {', '.join(order_terms)}
            LIMIT ?
            """,
            (safe_limit,),
        ).fetchall()
    finally:
        conn.close()

    existing = {j["job_id"]: j for j in ledger.list_jobs_with_details()}
    accepted_jobs: list[dict[str, Any]] = []
    tracker_updates: list[dict[str, Any]] = []
    conflicts: list[dict[str, Any]] = []
    rejects: list[dict[str, Any]] = []

    for r in rows:
        d = dict(r)
        url = str(d.get("job_url") or "").strip()
        title = str(d.get("title") or "").strip()
        if not title or not is_public_http_url(url):
            rejects.append({"job_id": d.get("job_id"), "reason": "Missing title or non-public URL"})
            continue
        jid = str(d["job_id"])
        comp = str(d.get("company") or "Unknown").strip()
        loc_str = str(d.get("location") or "")
        raw_rt = str(d.get("remote_type") or "")
        wm = normalize_work_mode(raw_rt, loc_str)
        remote_scope = (
            "india" if (raw_rt.lower() == "remote_india" or ("remote" in loc_str.lower() and "india" in loc_str.lower()))
            else ("worldwide" if raw_rt.lower() == "remote_worldwide" else "unknown")
        )
        desc = str(d.get("description") or "")[:8000]
        raw_exp_hint = str(d.get("experience_range_raw") or "").strip()
        exp_min, exp_max, exp_quote = extract_experience_bounds(f"{title}\n{raw_exp_hint}\n{desc}")
        accepted_jobs.append({
            "job_id": jid,
            "company_id": f"co-{stable_hash(comp.lower(), 10)}",
            "company": comp,
            "title": title,
            "location": loc_str,
            "work_mode": wm,
            "remote_scope": remote_scope,
            "experience_min_years": exp_min,
            "experience_max_years": exp_max,
            "experience_raw": exp_quote or raw_exp_hint or "",
            "description": desc,
            "posted_at": d.get("posted_at"),
            "official_apply_url": url,
            "source_url": canonicalize_url(url),
        })
        app_st = str(r["application_status"] or "").strip().upper()
        dec_st = str(r["decision_status"] or "").strip().upper()
        row_st = str(r["status"] or "").strip().upper()
        if app_st in {"APPLIED_CONFIRMED", "CONFIRMED_SUBMITTED", "SELF_REPORTED"} or row_st.startswith("APPLIED"):
            raw_st = app_st if app_st in {"APPLIED_CONFIRMED", "CONFIRMED_SUBMITTED", "SELF_REPORTED"} else row_st
        elif dec_st in {"APPROVED", "APPLIED", "REJECTED", "DISMISSED", "ARCHIVED", "SKIPPED"}:
            raw_st = dec_st
        elif app_st not in {"", "NOT_APPLIED", "NONE", "UNKNOWN"}:
            raw_st = app_st
        else:
            raw_st = row_st or "new"
        mapped = _normalize_status(raw_st)
        if mapped != "new":
            if jid in existing and existing[jid]["tracker_status"] != mapped:
                conflicts.append({
                    "job_id": jid,
                    "existing_status": existing[jid]["tracker_status"],
                    "incoming_status": mapped,
                    "resolution": f"Keep existing '{existing[jid]['tracker_status']}' unless confirmed",
                })
            else:
                tracker_updates.append({"job_id": jid, "status": mapped, "note": f"Migrated from legacy status {raw_st}", "recorded_by": "LegacySQLiteImport"})

    return {
        "source_kind": "legacy_sqlite",
        "fingerprint": stable_hash(f"{src}:{total_jobs}", 24),
        "total_source_rows": total_jobs,
        "preview_limit": limit,
        "summary": {
            "jobs_accepted": len(accepted_jobs),
            "tracker_updates": len(tracker_updates),
            "conflicts": len(conflicts),
            "rejects": len(rejects),
        },
        "companies": [],
        "jobs": accepted_jobs,
        "tracker_updates": tracker_updates,
        "conflicts": conflicts,
        "rejects": rejects,
    }
