import os
import sys
import asyncio
import sqlite3

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from modules.url_validator import batch_validate_jobs, IRRELEVANT_TITLES

DB_PATH = os.path.join(BASE_DIR, "db", "jobs_ledger.sqlite")


async def main():
    if not os.path.exists(DB_PATH):
        print(f"Database not found at {DB_PATH}")
        return

    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("SELECT job_id, title, company, location, job_url, portal, selection_score, status FROM jobs_ledger")
    rows = c.fetchall()

    jobs = []
    for r in rows:
        jobs.append({
            "job_id": r[0],
            "title": r[1],
            "company": r[2],
            "location": r[3],
            "job_url": r[4],
            "portal": r[5],
            "selection_score": r[6],
            "status": r[7]
        })

    print(f"Loaded {len(jobs)} jobs from database. Validating live link freshness concurrently...")
    validated = await batch_validate_jobs(jobs, concurrency=10)

    active_jobs = []
    expired_or_dead = []
    irrelevant_jobs = []

    for j in validated:
        title_lower = j["title"].lower()
        # check relevance
        is_irrelevant = any(bad in title_lower for bad in IRRELEVANT_TITLES)
        if is_irrelevant:
            irrelevant_jobs.append(j)
            continue

        if j["is_link_active"]:
            active_jobs.append(j)
        else:
            expired_or_dead.append(j)

    print(f"\nAudit Summary:")
    print(f"Total Evaluated: {len(jobs)}")
    print(f"Active & Open Jobs: {len(active_jobs)}")
    print(f"Expired / Closed / Dead Links: {len(expired_or_dead)}")
    print(f"Irrelevant (Non-Tech) Jobs: {len(irrelevant_jobs)}")

    print("\n--- SAMPLE EXPIRED / CLOSED POSTINGS TO PURGE ---")
    for j in expired_or_dead[:10]:
        print(f"[{j['company']}] {j['title']} -> {j['job_url']}")
        print(f"   Reason: {j['link_status_reason']}")

    print("\n--- SAMPLE ACTIVE WORKING POSTINGS ---")
    for j in active_jobs[:10]:
        print(f"[{j['company']}] {j['title']} -> {j['job_url']}")
        print(f"   Page Title: {j['url_health']['page_title']}")

    # Purge expired and irrelevant records from database
    to_delete = [j["job_id"] for j in (expired_or_dead + irrelevant_jobs)]
    if to_delete:
        c.executemany("DELETE FROM jobs_ledger WHERE job_id = ?", [(jid,) for jid in to_delete])
        conn.commit()
        print(f"\nPurged {len(to_delete)} stale/irrelevant records from SQLite database.")

    # Check remaining count
    c.execute("SELECT COUNT(*) FROM jobs_ledger")
    rem = c.fetchone()[0]
    print(f"Remaining active jobs in database: {rem}")
    conn.close()


if __name__ == "__main__":
    asyncio.run(main())
