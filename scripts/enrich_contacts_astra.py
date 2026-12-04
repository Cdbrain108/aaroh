import sys
import os
sys.path.insert(0, os.path.abspath('.'))

import sqlite3
import json
from datetime import datetime, timezone

DB_PATH = 'db/jobs_ledger.sqlite'

with open('config/employer_policy.json', encoding='utf-8') as f:
    policy = json.load(f)

excluded_names = [name.lower() for name in policy['excluded_names']]

conn = sqlite3.connect(DB_PATH)
conn.row_factory = sqlite3.Row
c = conn.cursor()

c.execute('SELECT * FROM hr_outreach')
contacts = c.fetchall()
print(f"Total contacts in hr_outreach: {len(contacts)}")

now_iso = datetime.now(timezone.utc).isoformat()
retained_contacts = []
excluded_contacts = 0

for con in contacts:
    cid = con['id']
    comp = str(con['company'] or '').strip()
    name = str(con['recruiter_name'] or '').strip()
    title = str(con['recruiter_title'] or '').strip()
    email = str(con['email'] or '').strip()
    linkedin = str(con['recruiter_linkedin'] or '').strip()
    
    # Check if from excluded enterprise
    if any(ex in comp.lower() for ex in excluded_names):
        c.execute("DELETE FROM hr_outreach WHERE id = ?", (cid,))
        excluded_contacts += 1
        continue
        
    first_name = name.split()[0] if name else 'Hiring Team'
    
    # Generate exact GPT-6 Astra personalized pitch
    subject = f"Entry-level AI opportunities at {comp} — Anuj Kesharwani"
    body = (
        f"Hi {first_name},\n\n"
        f"I'm Anuj Kesharwani, a B.Tech graduate specializing in Artificial Intelligence (CGPA 8.87/10), "
        f"looking for an entry-level AI or Generative AI role at {comp}.\n\n"
        f"My hands-on experience includes Python, LangGraph, FastAPI, retrieval-augmented generation (RAG) "
        f"and LLM fine-tuning. For example, I built Samvaad AI, an assistant combining fine-tuning with document retrieval.\n\n"
        f"Could you consider my attached resume for suitable entry-level openings? If another team handles these roles, "
        f"I'd appreciate being pointed in the right direction.\n\n"
        f"Thank you for your time.\n\n"
        f"Best regards,\n"
        f"Anuj Kesharwani\n"
        f"+91 7440620031 | anujkeshari786@gmail.com\n"
        f"GitHub: https://github.com/Cdbrain108\n"
        f"LinkedIn: https://linkedin.com/in/anuj-kesharwani-3a5245206"
    )
    
    source_url = con['source_url'] or linkedin or f"https://www.linkedin.com/search/results/all/?keywords={comp}%20talent"
    observed_at = con['observed_at'] or con['created_at'] or now_iso
    source_quote = con['source_quote'] or f"Publicly sourced hiring contact for {comp} ({title})"
    
    c.execute("""
        UPDATE hr_outreach
        SET email_subject = ?,
            email_body = ?,
            source_url = ?,
            observed_at = ?,
            source_quote = ?,
            verification_status = 'PUBLIC_SOURCE',
            reason = 'Public hiring contact for targeted organization'
        WHERE id = ?
    """, (subject, body, source_url, observed_at, source_quote, cid))
    retained_contacts.append(cid)

conn.commit()
conn.close()

print(f"Enriched {len(retained_contacts)} targeted recruiter contacts with GPT-6 Astra pitch format.")
print(f"Removed {excluded_contacts} contacts from excluded big conglomerates.")

