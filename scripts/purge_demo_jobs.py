import sqlite3
import os

DB_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "db", "jobs_ledger.sqlite")
conn = sqlite3.connect(DB_PATH)
c = conn.cursor()
c.execute("DELETE FROM jobs_ledger WHERE job_id LIKE 'demo_job_%'")
conn.commit()
c.execute("SELECT COUNT(*) FROM jobs_ledger")
print(f"Purged all demo synthetic jobs! Remaining active real jobs: {c.fetchone()[0]}")
conn.close()
