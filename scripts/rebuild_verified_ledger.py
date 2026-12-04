"""Reclassify existing rows without deleting jobs, contacts or application history."""
import json
import sqlite3
import sys
from pathlib import Path
from datetime import datetime, timezone

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))


def rebuild():
    from db.database import DB_PATH, init_db, SessionLocal, JobPosting, HROutreach, STICKY_STATUSES
    from modules.candidate import load_candidate_profile
    from modules.opportunity_policy import assess_opportunity
    from modules.vacancy_contract import readiness
    from modules.job_serialization import json_object
    backup=ROOT/'artifacts'/('ledger_before_reassessment_'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'.sqlite')
    with sqlite3.connect(Path(DB_PATH).resolve().as_uri()+'?mode=ro',uri=True) as source:
        with sqlite3.connect(backup) as target: source.backup(target)
    init_db();profile=load_candidate_profile();counts={'records':0,'verified':0,'review':0,'excluded':0,'contacts_need_source':0}
    with SessionLocal() as db:
        for row in db.query(JobPosting).all():
            job=row.to_dict();assessment=assess_opportunity(job,profile);contract=readiness(job,assessment)
            row.eligibility_status=assessment['status'];row.eligibility_reason=assessment['summary']
            row.availability_status=contract['availability_status']
            row.matched_skills=json.dumps(assessment['matched_skills']);row.missing_skills=json.dumps(assessment['required_skill_gaps'])
            evidence=json_object(row.evidence);evidence['assessment']=assessment;row.evidence=json.dumps(evidence)
            row.intake_status='VERIFIED' if contract['shortlist_ready'] else 'NEEDS_REVIEW'
            if row.status not in STICKY_STATUSES:
                row.status='READY_TO_APPLY' if contract['shortlist_ready'] else 'NEEDS_REVIEW'
            counts['records']+=1
            counts['verified' if contract['shortlist_ready'] else 'excluded' if assessment['status']=='INELIGIBLE' else 'review']+=1
        for contact in db.query(HROutreach).all():
            if contact.verification_status=='VERIFIED':
                contact.verification_status='NEEDS_SOURCE';counts['contacts_need_source']+=1
        db.commit()
    return {**counts,'backup':str(backup)}


if __name__=='__main__':
    print(json.dumps(rebuild(),indent=2))
