import sqlite3
import os

DB_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "db", "jobs_ledger.sqlite")
conn = sqlite3.connect(DB_PATH)
c = conn.cursor()
c.execute("SELECT job_id, company, title, location, selection_score, job_url, portal FROM jobs_ledger ORDER BY selection_score DESC")
rows = c.fetchall()
print(f"Total verified active real jobs: {len(rows)}")
for r in rows:
    print(f"- [{r[1]}] {r[2]} ({r[3]}) | Score: {r[4]}% | Portal: {r[6]} | URL: {r[5]}")
conn.close()
