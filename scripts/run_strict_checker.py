"""
Strict Checker Rescoring Engine for Anuj Kesharwani
===================================================
Re-evaluates every job in the database with strict hiring-manager standards:
1. Calculates exact missing skills (e.g. Docker, Redis, Celery, AWS Bedrock, LangSmith).
2. Assigns a brutal Crackability Rating:
   - PERFECTLY_CRACKABLE (You are top 1% fresher match, immediate joiner advantage)
   - CRACKABLE_WITH_PREP (High potential, but prep 1-2 missing tools before interview)
   - AVOID_SENIOR_TRAP (Hard filter on 4+ yrs corporate tenure, skip to save time)
3. Dispatches the Top Perfectly Crackable Jobs + Gap Analysis to Telegram!
"""

import os
import sys
import json
import asyncio
from typing import List, Dict, Any

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from db.database import SessionLocal, JobPosting, upsert_job
from modules.selection_scorer import deterministic_score, load_candidate_profile
from modules.telegram_bot import send_telegram_message


def run_strict_checker():
    print("Running Strict Checker on all indexed jobs in ledger...")
    profile = load_candidate_profile()
    db = SessionLocal()

    jobs = db.query(JobPosting).all()
    print(f"Total jobs to evaluate: {len(jobs)}")

    crackable_jobs = []
    prep_jobs = []
    traps = []

    for j in jobs:
        j_dict = j.to_dict()
        res = deterministic_score(j_dict, profile)

        # Update fields
        j.selection_score = res.selection_probability
        j.freshness_score = res.freshness_score
        j.experience_fit_score = res.experience_fit_score
        j.stack_overlap_score = res.stack_overlap_score
        j.friction_score = res.friction_score
        j.matching_projects = json.dumps(res.matching_projects)
        j.tailored_pitch = res.tailored_pitch
        j.missing_skills = json.dumps(res.missing_skills)
        j.crackability = res.crackability
        j.gap_analysis = res.gap_analysis
        j.status = res.recommended_status if j.status not in ["APPLIED_SUCCESSFULLY", "APPROVED_BY_USER"] else j.status

        item = {
            "id": j.job_id,
            "title": j.title,
            "company": j.company,
            "location": j.location,
            "score": res.selection_probability,
            "crackability": res.crackability,
            "missing_skills": res.missing_skills,
            "gap_analysis": res.gap_analysis,
            "url": j.job_url,
            "pitch": res.tailored_pitch
        }

        if res.crackability == "PERFECTLY_CRACKABLE":
            crackable_jobs.append(item)
        elif res.crackability == "CRACKABLE_WITH_PREP":
            prep_jobs.append(item)
        else:
            traps.append(item)

    db.commit()
    db.close()

    print("\n" + "=" * 80)
    print("STRICT CHECKER RESULTS SUMMARY:")
    print(f"🟢 PERFECTLY CRACKABLE (Zero Blocker / Top 1% Fit): {len(crackable_jobs)}")
    print(f"🟡 CRACKABLE WITH PREP (Needs 1-2 Tool Brushups):    {len(prep_jobs)}")
    print(f"🔴 SENIORITY TRAPS (Skip - Automated HR Filter):    {len(traps)}")
    print("=" * 80)

    # Sort crackable jobs by highest selection score
    crackable_jobs.sort(key=lambda x: x["score"], reverse=True)

    print("\nTOP 5 PERFECTLY CRACKABLE ROLES FOR ANUJ:")
    for idx, c in enumerate(crackable_jobs[:5], 1):
        print(f"[{idx}] {c['title']} @ {c['company']}")
        print(f"    Location: {c['location']} | Score: {c['score']}%")
        print(f"    Missing Skills: {c['missing_skills'] or 'None! Complete Stack Match'}")
        print(f"    Strategy: {c['gap_analysis']}")
        print("-" * 80)

    # Dispatch Strict Checker Telegram Alert
    if crackable_jobs:
        tg_text = (
            f"🎯 *Strict Checker Analysis: Perfectly Crackable Jobs*\n\n"
            f"Candidate: *Anuj Kesharwani* (B.Tech AI 2024)\n"
            f"🟢 *{len(crackable_jobs)}* roles identified where you have an **unfair competitive advantage**:\n\n"
        )
        for idx, c in enumerate(crackable_jobs[:4], 1):
            clean_t = c['title'].replace('*', '')
            clean_co = c['company'].replace('*', '')
            missing_disp = ", ".join(c['missing_skills']) if c['missing_skills'] else "None! (100% Match)"
            tg_text += f"{idx}. *{clean_t}*\n"
            tg_text += f"   🏢 {clean_co} | 📍 {c['location']}\n"
            tg_text += f"   ⭐ Selection Odds: `{c['score']}%`\n"
            tg_text += f"   ⚠️ Missing in JD: `{missing_disp}`\n"
            tg_text += f"   🔗 [View Job Opening]({c['url']})\n\n"

        tg_text += "💡 *Strict Advice:* Apply to these first! In the interview, demo your *Samvaad LoRA fine-tuning* repo and *BPE tokenizer* from Shodh AI to seal the deal."
        try:
            asyncio.run(send_telegram_message(tg_text))
            print("[Telegram Alert Sent] Strict checker breakdown pushed to your phone!")
        except Exception as e:
            print(f"[Telegram error]: {e}")

    return {
        "perfectly_crackable": len(crackable_jobs),
        "crackable_with_prep": len(prep_jobs),
        "seniority_traps": len(traps)
    }


if __name__ == "__main__":
    run_strict_checker()
