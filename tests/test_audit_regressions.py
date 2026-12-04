"""Focused regression tests for false verification, synthetic walk-ins, employer exclusions, preserved decisions, cache isolation, expiry and failed-cycle recovery."""
import asyncio
import json
import sqlite3
import pytest
from datetime import datetime, timezone, timedelta
from pathlib import Path

from modules.dashboard_api import DashboardStore
from modules.opportunity_policy import assess_opportunity
from modules.vacancy_contract import readiness, verification_status
from modules.walkin_scout import classify_event, get_all_walkin_drives, get_walkin_statistics, init_walkin_table


def test_false_verification_cannot_be_granted_without_real_evidence(tmp_path):
    """Jobs without real HTTP verification must not be marked shortlist_ready or OPEN."""
    now = datetime.now(timezone.utc)
    job = {
        'id': 1,
        'job_id': 'job-fake-test',
        'title': 'AI Engineer',
        'company': 'Target Corp',
        'job_url': 'https://example.com/jobs/ai-eng',
        'description': 'A substantive role in Generative AI and LLM development requiring 0-1 years of experience with Python and PyTorch. ' * 5,
        'availability_status': 'OPEN',
        'evidence': {
            'verification': {
                'identity_verified': False,
                'application_route_verified': False,
                'state': 'UNKNOWN',
                'checked_at': now.isoformat(),
                'expires_at': (now + timedelta(hours=24)).isoformat(),
                'checked_url': 'https://example.com/jobs/ai-eng'
            }
        }
    }
    profile = {
        'core_skills': ['Python', 'PyTorch', 'Generative AI'],
        'career_preferences': {'years_of_experience': 1.0}
    }
    ass = assess_opportunity(job, profile)
    ready = readiness(job, ass)
    assert not ready['shortlist_ready'], "Job with unverified application route must not be shortlist_ready"


def test_verification_expiry_removes_shortlist_readiness():
    """When a verification timestamp is in the past, readiness must fail."""
    now = datetime.now(timezone.utc)
    expired = now - timedelta(hours=2)
    checked = now - timedelta(hours=26)
    from modules.vacancy_contract import content_digest
    desc = 'A substantive role in Generative AI and LLM development requiring 0-1 years of experience with Python and PyTorch. ' * 5
    job = {
        'id': 2,
        'job_id': 'job-expired-test',
        'title': 'Generative AI Engineer',
        'company': 'Target Corp',
        'job_url': 'https://example.com/jobs/genai',
        'description': desc,
        'availability_status': 'OPEN',
        'evidence': {
            'verification': {
                'identity_verified': True,
                'application_route_verified': True,
                'state': 'OPEN',
                'application_url': 'https://example.com/jobs/genai/apply',
                'checked_at': checked.isoformat(),
                'expires_at': expired.isoformat(),
                'checked_url': 'https://example.com/jobs/genai',
                'company': 'Target Corp',
                'title': 'Generative AI Engineer',
                'content_hash': content_digest(desc)
            }
        }
    }
    status, reason = verification_status(job, now=now)
    assert status == 'UNKNOWN', "Expired check must evaluate to UNKNOWN"
    assert 'expiry' in reason.lower()


def test_synthetic_walkins_retired_and_excluded_from_counts(tmp_path):
    """Synthetic walk-in records with no announcement evidence must be RETIRED_SEED and excluded."""
    db_file = tmp_path / 'walkin_test.sqlite'
    init_walkin_table(str(db_file))
    
    with sqlite3.connect(db_file) as db:
        db.execute("""
            INSERT INTO walkin_drives (drive_id, company, role_title, drive_dates, reporting_time, venue_address, city, notes, verified_status, created_at)
            VALUES ('event_synth_01', 'Mock Corp', 'AI Engineer', '2026-11-25', '10:00 AM', 'Hitech City', 'Hyderabad',
                    'Retired synthetic record; no current source evidence.', 'NEEDS_REVIEW', '2026-11-22')
        """)
        db.commit()

    init_walkin_table(str(db_file))
    stats = get_walkin_statistics(str(db_file))
    drives = get_all_walkin_drives(db_path=str(db_file))

    assert stats['total_drives'] == 0, "Retired synthetic drives must not count in total_drives"
    assert stats['active_verified'] == 0, "Verified active drives must be 0"
    assert len(drives) == 0, "Retired synthetic drives must be excluded from active listing"


def test_employer_exclusions_apply_to_walkins():
    """Walk-ins for excluded employers must be rejected as INELIGIBLE."""
    job = {
        'title': 'Walk-In Python AI Developer',
        'company': 'Blacklisted Company',
        'opportunity_type': 'walkin',
        'job_url': 'https://example.com/walkin',
        'description': 'Walk in drive for Generative AI developer with Python skills. ' * 5
    }
    profile = {
        'core_skills': ['Python', 'Generative AI'],
        'career_preferences': {'years_of_experience': 1.0}
    }
    
    from unittest.mock import patch
    with patch('modules.vacancy_contract.employer_assessment', return_value={'status': 'EXCLUDED', 'reason': 'Employer excluded by targeting preference.'}):
        ass = assess_opportunity(job, profile)
        assert ass['status'] == 'INELIGIBLE', "Walk-in with excluded employer must be INELIGIBLE"
        assert any('excluded' in r.lower() for r in ass['reasons'])


def test_dashboard_store_cache_isolation(tmp_path):
    """Two DashboardStore instances must not share _cached_scope or _assessment_cache."""
    db1 = tmp_path / "store1.sqlite"
    db2 = tmp_path / "store2.sqlite"
    
    def setup_db(p):
        with sqlite3.connect(p) as conn:
            conn.execute("""
                CREATE TABLE jobs_ledger (
                    id INTEGER PRIMARY KEY, job_id TEXT, title TEXT, company TEXT,
                    location TEXT, job_url TEXT, portal TEXT, description TEXT,
                    date_posted TEXT, created_at TEXT, updated_at TEXT,
                    missing_skills TEXT, lead_only INTEGER DEFAULT 0,
                    description_source TEXT DEFAULT 'test', posted_at TEXT,
                    posted_at_precision TEXT, eligibility_status TEXT,
                    availability_status TEXT, remote_type TEXT, visa_sponsorship TEXT,
                    salary_min REAL, salary_max REAL, track TEXT, evidence TEXT,
                    matched_skills TEXT, availability_checked_at TEXT,
                    availability_expires_at TEXT, eligibility_reason TEXT,
                    full_description INTEGER DEFAULT 1, shortlist_ready INTEGER DEFAULT 0,
                    fit_score REAL DEFAULT 0, review_reasons TEXT, status TEXT DEFAULT 'DISCOVERED',
                    intake_status TEXT DEFAULT 'DISCOVERED'
                )
            """)
            conn.execute("""
                CREATE VIEW IF NOT EXISTS opportunity_snapshots AS
                SELECT *, 0 as demo_record, 0 as selection_score, '' as country, '' as experience_range_raw,
                       '' as visa_evidence, '' as candidate_match_summary FROM jobs_ledger
            """)
    setup_db(db1)
    setup_db(db2)

    s1 = DashboardStore(db1)
    s2 = DashboardStore(db2)

    assert s1._cached_scope is not s2._cached_scope, "Instances must have distinct scope caches"
    assert s1._assessment_cache is not s2._assessment_cache, "Instances must have distinct assessment caches"

    s1._cached_scope['audit'] = (12345, ['job1'])
    assert 'audit' not in s2._cached_scope, "Cache pollution between store instances detected"


def test_profile_change_invalidates_stale_assessment(tmp_path):
    """When candidate profile changes, stored assessment is recomputed."""
    db_file = tmp_path / "ledger.sqlite"
    with sqlite3.connect(db_file) as conn:
        conn.execute("""
            CREATE TABLE jobs_ledger (
                id INTEGER PRIMARY KEY, job_id TEXT, title TEXT, company TEXT,
                location TEXT, job_url TEXT, portal TEXT, description TEXT,
                date_posted TEXT, created_at TEXT, updated_at TEXT,
                missing_skills TEXT, lead_only INTEGER DEFAULT 0,
                description_source TEXT DEFAULT 'test', posted_at TEXT,
                posted_at_precision TEXT, eligibility_status TEXT,
                availability_status TEXT, remote_type TEXT, visa_sponsorship TEXT,
                salary_min REAL, salary_max REAL, track TEXT, evidence TEXT,
                matched_skills TEXT, availability_checked_at TEXT,
                availability_expires_at TEXT, eligibility_reason TEXT,
                full_description INTEGER DEFAULT 1, shortlist_ready INTEGER DEFAULT 0,
                fit_score REAL DEFAULT 0, review_reasons TEXT, status TEXT DEFAULT 'DISCOVERED',
                intake_status TEXT DEFAULT 'DISCOVERED'
            )
        """)
        conn.execute("""
            CREATE VIEW IF NOT EXISTS opportunity_snapshots AS
            SELECT *, 0 as demo_record, 0 as selection_score, '' as country, '' as experience_range_raw,
                   '' as visa_evidence, '' as candidate_match_summary FROM jobs_ledger
        """)
        # Insert a job with a stale stored assessment for a profile with Rust skill
        stale_evidence = json.dumps({
            'assessment': {
                'status': 'ELIGIBLE',
                'summary': 'Stale match',
                'matched_skills': ['Rust'],
                'required_skill_gaps': [],
                'opportunity_type': 'job',
                'access': {'remote_type': 'onsite', 'visa_sponsorship': 'NO', 'quote': ''},
                'reasons': [],
                'profile_hash': 'old_profile_hash_123',
                'content_hash': 'different_hash'
            }
        })
        conn.execute("""
            INSERT INTO jobs_ledger (id, job_id, title, company, job_url, description, evidence, availability_status)
            VALUES (1, 'j1', 'AI Engineer', 'Innovate AI', 'https://example.com/j1',
                    'A role in Generative AI requiring Python and PyTorch. ' || 'Experience in LLM. ' || 'More text for length. ' || '1234567890 1234567890 1234567890 1234567890 1234567890 1234567890 1234567890 1234567890 1234567890 1234567890 1234567890',
                    ?, 'OPEN')
        """, (stale_evidence,))
        conn.commit()

    store = DashboardStore(db_file)
    row = store.classified_jobs()[0]
    # Because profile hash doesn't match the stale one, it should recompute using candidate's actual profile (which doesn't have Rust)
    assert row['matched_skills'] != ['Rust'], "Stale assessment must not be blindly reused when profile hash differs"


def test_sticky_user_decisions_preserved_during_rechecks():
    """Jobs with user decisions like APPLIED_CONFIRMED or SKIPPED must not be overwritten to NEEDS_REVIEW."""
    from scripts.refresh_verified_opportunities import STICKY_STATUSES
    assert 'APPLIED_CONFIRMED' in STICKY_STATUSES
    assert 'CONFIRMED_SUBMITTED' in STICKY_STATUSES
    assert 'APPROVED' in STICKY_STATUSES
    assert 'SKIPPED' in STICKY_STATUSES
    assert 'REJECTED' in STICKY_STATUSES
    assert 'ARCHIVED_CLOSED' in STICKY_STATUSES
