"""Clean, deduplicate, re-verify state, and re-assess a jobs_ledger.sqlite database."""
import argparse
import json
import re
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import db.database as database
from modules.candidate import load_candidate_profile, profile_hash as compute_profile_hash
from modules.job_policy import is_valid_job_url
from modules.opportunity_policy import POLICY_VERSION, assess_opportunity
from modules.selection_scorer import deterministic_score
from modules.vacancy_contract import (
    USER_DECISION_STATUSES,
    policy_digest,
    posting_fingerprint,
    readiness,
    specific_posting_url,
    utc_time,
    verification_status,
)
from modules.vacancy_identity import normalize_portal_name, source_identity, unswap_title_company
from modules.walkin_scout import init_walkin_table

HACKATHON_RE = re.compile(r"\b(hackathon|webinar|workshop|conference|blog|meetup)\b", re.I)
WALKIN_RE = re.compile(r"\b(walk[\s-]?in|off[\s-]?campus|hiring drive|recruitment drive|career fair|job fair)\b", re.I)
PORTAL_COMPANY_NAMES = {"lever", "greenhouse", "ashby", "linkedin", "indeed", "naukri", "glassdoor", "imdb", "chatgpt"}
SEO_TITLE_RE = re.compile(
    r"(?:\b\d+\s+(?:days?|hours?|weeks?|months?)\s+ago\b|\bopen\s+(?:positions|roles)\b|\bopenings?\s+in\b|updated daily by otto roles|\b\d+\+\s+openings\b)",
    re.I,
)


def repair_database(db_path: Path) -> dict:
    db_path = Path(db_path).resolve()
    engine = create_engine(
        f"sqlite:///{db_path}",
        connect_args={"check_same_thread": False},
        future=True,
    )
    database.DB_PATH = db_path
    database.engine = engine
    database.SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    database.init_db()
    init_walkin_table(db_path)

    profile = load_candidate_profile()
    p_hash = compute_profile_hash(profile)[:16]
    pol_hash = policy_digest()
    stats = {
        "hr_deleted": 0,
        "hr_demoted_unverified": 0,
        "walkins_retired": 0,
        "jobs_swapped_fixed": 0,
        "jobs_junk_deleted": 0,
        "jobs_reassessed": 0,
        "availability_reset": 0,
        "decisions_backfilled": 0,
        "total_jobs": 0,
    }

    with database.SessionLocal() as session:
        # 1. Clean fabricated hr_outreach leads
        for row in list(session.query(database.HROutreach).all()):
            src = str(row.source_url or "")
            li = str(row.recruiter_linkedin or "")
            status = str(row.status or "")
            is_google_search = "google.com/search" in src.lower() or "google.com/search" in li.lower()
            is_guessed_profile = "/in/" in li.lower() and not (src and "linkedin.com/in/" in src.lower())
            if (is_google_search or is_guessed_profile) and status != "SENT":
                session.delete(row)
                stats["hr_deleted"] += 1
            else:
                if row.verification_status == "PUBLIC_SOURCE":
                    row.verification_status = "UNVERIFIED"
                    stats["hr_demoted_unverified"] += 1

        # 2. Clean jobs_ledger: junk URLs, swapped company/title, nan strings, legacy gcp_ provenance, full reassessment
        protected = set(database.STICKY_STATUSES) | set(USER_DECISION_STATUSES)
        for job in list(session.query(database.JobPosting).all()):
            url = str(job.job_url or "").strip()
            url_low = url.lower()
            has_decision = (
                job.status in protected
                or job.decision_status in USER_DECISION_STATUSES
            )
            title_str = str(job.title or "").strip()
            comp_str = str(job.company or "").strip()
            raw = job.to_dict()
            ev = database.json_object(raw.get("evidence"))
            ver_check = database.json_object(ev.get("verification"))
            is_single_verified = bool(ver_check.get("identity_verified") and ver_check.get("single_posting"))
            is_non_job_junk = (
                (not url_low.startswith("file://") and (not is_valid_job_url(url) or (not specific_posting_url(url) and not is_single_verified)))
                or bool(SEO_TITLE_RE.search(title_str) or SEO_TITLE_RE.search(comp_str))
            )
            if is_non_job_junk and not has_decision:
                session.delete(job)
                stats["jobs_junk_deleted"] += 1
                continue

            # Clean literal nan / None / null description stubs and normalize portal casing
            desc_clean = str(job.description or "").strip()
            if desc_clean.lower() in {"", "nan", "none", "null", "<na>", "nat"}:
                job.description = ""
                job.lead_only = True
                job.description_source = "snippet"
                desc_clean = ""
            elif len(desc_clean) < 200:
                job.lead_only = True

            # Restore honest jobspy provenance on legacy GCP-synced full JDs migrated from old schema without description_source
            if (
                str(job.job_id or "").startswith("gcp_")
                and len(desc_clean) >= 200
                and str(job.description_source or "") == "snippet"
                and ev.get("scouted_by") == "GCP Cloud Worker Scout"
                and str(job.portal or "").lower() in {"indeed", "linkedin", "naukri", "glassdoor"}
            ):
                job.description_source = "jobspy"
                job.lead_only = False

            job.portal = normalize_portal_name(job.portal)

            # Fix swapped Company / Title & portal-as-company placeholders
            new_t, new_c = unswap_title_company(job.title, job.company)
            if new_t != (job.title or "").strip() or new_c != (job.company or "").strip():
                job.title, job.company = new_t, new_c
                stats["jobs_swapped_fixed"] += 1
            if str(job.company or "").strip().lower() in PORTAL_COMPANY_NAMES:
                job.company = "Organization not stated"

            raw = job.to_dict()
            ev = database.json_object(raw.get("evidence"))

            # Re-verify availability state strictly from verification evidence
            avail_state, avail_reason = verification_status(raw)
            if job.availability_status != avail_state:
                job.availability_status = avail_state
                check = database.json_object(ev.get("verification"))
                job.availability_checked_at = utc_time(check.get("checked_at"))
                job.availability_expires_at = utc_time(check.get("expires_at"))
                stats["availability_reset"] += 1

            # Force clean reassessment with current policy & profile
            assessment = assess_opportunity(job.to_dict(), profile)
            c_hash = posting_fingerprint({**job.to_dict(), "evidence": ev})
            assessment["profile_hash"] = p_hash
            assessment["content_hash"] = c_hash
            assessment["policy_hash"] = pol_hash
            assessment["matcher_version"] = POLICY_VERSION
            ev["assessment"] = assessment
            job.evidence = json.dumps(ev)
            job.profile_hash = p_hash
            job.content_hash = c_hash
            job.eligibility_status = assessment["status"]
            job.eligibility_reason = assessment["summary"]
            job.matched_skills = json.dumps(assessment["matched_skills"])
            job.missing_skills = json.dumps(assessment["required_skill_gaps"])

            contract = readiness({**job.to_dict(), "evidence": ev}, assessment)
            if job.decision_status in USER_DECISION_STATUSES:
                if job.decision_status == "APPLIED" and job.status not in database.STICKY_STATUSES:
                    job.status = "APPLIED"
                elif job.decision_status in {"DISMISSED", "ARCHIVED", "REJECTED", "SKIPPED"}:
                    job.status = job.decision_status
            elif job.status in USER_DECISION_STATUSES:
                job.decision_status = job.status
            elif job.status not in database.STICKY_STATUSES:
                job.status = (
                    "ARCHIVED_CLOSED"
                    if contract["availability_status"] == "CLOSED"
                    else "READY_TO_APPLY"
                    if contract["shortlist_ready"]
                    else "NEEDS_REVIEW"
                    if assessment["status"] != "INELIGIBLE"
                    else "SKIPPED_LOW_ODDS"
                )

            # Backfill durable UserDecision row
            if job.decision_status in USER_DECISION_STATUSES:
                existing_dec = (
                    session.query(database.UserDecision)
                    .filter(database.UserDecision.job_id == job.job_id)
                    .first()
                )
                if not existing_dec:
                    session.add(
                        database.UserDecision(
                            job_id=job.job_id,
                            decision=job.decision_status,
                            title=job.title,
                            company=job.company,
                            portal=job.portal,
                            job_url=job.job_url,
                            source="repair_backfill",
                        )
                    )
                    stats["decisions_backfilled"] += 1

            if assessment["status"] == "ELIGIBLE":
                score = deterministic_score(job.to_dict(), profile)
                job.selection_score = score.fit_score
                job.freshness_score = score.freshness_score
                job.experience_fit_score = score.experience_fit_score
                job.stack_overlap_score = score.stack_overlap_score
                job.friction_score = score.friction_score
                job.score_explanation = json.dumps(
                    score.model_dump() if hasattr(score, "model_dump") else {"fit_score": score.fit_score}
                )
            else:
                job.selection_score = 0
                job.score_explanation = json.dumps({})
            stats["jobs_reassessed"] += 1

        stats["total_jobs"] = session.query(database.JobPosting).count()
        session.commit()

    # 3. Clean fake hackathon/blog entries from walkin_drives and checkpoint WAL
    with sqlite3.connect(str(db_path)) as conn:
        for row_id, company, role, notes, src_url, v_status in conn.execute(
            "SELECT id, company, role_title, notes, source_url, verified_status FROM walkin_drives"
        ).fetchall():
            blob = " ".join(str(x or "") for x in (company, role, notes, src_url))
            if v_status != "RETIRED_SEED" and HACKATHON_RE.search(blob) and not WALKIN_RE.search(blob):
                conn.execute(
                    "UPDATE walkin_drives SET verified_status='RETIRED_SEED' WHERE id=?",
                    (row_id,),
                )
                stats["walkins_retired"] += 1
        # 3. Deduplicate exact duplicate job_urls (preferring rows with user decisions or newer ids)
        seen_urls = {}
        for row_id, url, dec, st in conn.execute(
            "SELECT id, job_url, decision_status, status FROM jobs_ledger ORDER BY id ASC"
        ).fetchall():
            u = str(url or "").strip()
            if not u:
                continue
            prev = seen_urls.get(u)
            if prev is None:
                seen_urls[u] = (row_id, dec, st)
            else:
                prev_id, prev_dec, prev_st = prev
                if dec in USER_DECISION_STATUSES and prev_dec not in USER_DECISION_STATUSES:
                    conn.execute("DELETE FROM jobs_ledger WHERE id=?", (prev_id,))
                    seen_urls[u] = (row_id, dec, st)
                else:
                    conn.execute("DELETE FROM jobs_ledger WHERE id=?", (row_id,))
                stats["total_jobs"] = max(0, stats["total_jobs"] - 1)
        conn.commit()
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        stats["total_jobs"] = conn.execute("SELECT COUNT(*) FROM jobs_ledger").fetchone()[0]
        integrity = conn.execute("PRAGMA integrity_check").fetchall()
        stats["integrity"] = [r[0] for r in integrity]

    return stats


def main():
    parser = argparse.ArgumentParser(description="Repair and normalize AutoApply-MCP SQLite ledger.")
    parser.add_argument("--db", type=Path, default=ROOT / "db" / "jobs_ledger.sqlite")
    args = parser.parse_args()
    result = repair_database(args.db)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
