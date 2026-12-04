import os
import sys
import json

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from db.database import SessionLocal, JobPosting
from modules.selection_scorer import deterministic_score, load_candidate_profile
from modules.url_validator import IRRELEVANT_TITLES


def rescore_all():
    db = SessionLocal()
    jobs = db.query(JobPosting).all()
    profile = load_candidate_profile()
    print(f"Rescoring all {len(jobs)} active jobs in SQLite with updated 4-factor formula...")

    updated_count = 0
    purged_count = 0

    for j in jobs:
        title_lower = (j.title or "").lower()
        if any(bad in title_lower for bad in IRRELEVANT_TITLES):
            db.delete(j)
            purged_count += 1
            continue

        raw = {
            "title": j.title,
            "company": j.company,
            "location": j.location,
            "description": j.description or j.title,
            "job_url": j.job_url,
            "portal": j.portal,
            "date_posted": j.date_posted or "Recently"
        }
        res = deterministic_score(raw, profile)

        j.selection_score = res.selection_probability
        j.freshness_score = res.freshness_score
        j.experience_fit_score = res.experience_fit_score
        j.stack_overlap_score = res.stack_overlap_score
        j.friction_score = res.friction_score
        j.matching_projects = json.dumps(res.matching_projects)
        j.tailored_pitch = res.tailored_pitch
        j.crackability = res.crackability
        j.gap_analysis = res.gap_analysis
        j.missing_skills = json.dumps(res.missing_skills)
        j.status = res.recommended_status

        updated_count += 1

    db.commit()
    print(f"Purged {purged_count} non-tech roles.")
    print(f"Successfully rescored {updated_count} jobs!")

    # Print top 15 jobs by selection probability
    top_jobs = db.query(JobPosting).order_by(JobPosting.selection_score.desc()).limit(15).all()
    print("\n--- TOP RANKED VERIFIED ACTIVE JOBS ---")
    for r in top_jobs:
        print(f"[{r.selection_score}%] {r.company} | {r.title} ({r.location}) | {r.status} | Crack: {r.crackability}")
        print(f"   URL: {r.job_url}")

    db.close()


if __name__ == "__main__":
    rescore_all()
