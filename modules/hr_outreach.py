import os
import sys
import re
import smtplib
import socket
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.mime.application import MIMEApplication
from typing import Dict, Any, List, Optional
import requests

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from dotenv import load_dotenv
from db.database import (
    create_hr_outreach,
    get_all_hr_outreach,
    update_hr_outreach_status,
    get_job_by_id
)

load_dotenv()

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RESUME_PATH = os.path.join(BASE_DIR, "config", "Resume.pdf")
if not os.path.exists(RESUME_PATH):
    RESUME_PATH = os.path.join(BASE_DIR, "config", "sample_resume.pdf")


def verify_mx_record(domain: str) -> bool:
    """
    Checks if domain has valid mail exchanger (MX) or address records.
    """
    try:
        # Standard socket getaddrinfo check
        socket.getaddrinfo(domain, 25, socket.AF_INET, socket.SOCK_STREAM)
        return True
    except Exception:
        # Check standard web hostname
        try:
            socket.gethostbyname(domain)
            return True
        except Exception:
            return False


def find_recruiters_via_dork(company: str, target_role: str = "AI Engineer") -> List[Dict[str, Any]]:
    from modules.evidence_discovery import discovery_projection
    return [{'name':c['name'],'title':c['role'],'linkedin':c.get('linkedin',''),'company':c['company'],
             'source_url':c['source_url']} for c in discovery_projection()['contacts']
            if c['company'].casefold() == company.casefold()]


def resolve_recruiter_email(recruiter_name: str, company: str) -> Dict[str, Any]:
    from modules.evidence_discovery import discovery_projection
    contacts = [c for c in discovery_projection()['contacts'] if c['company'].casefold() == company.casefold() and c.get('email')]
    if not contacts:
        return {'email':'','verification_score':0,'verification_status':'NOT_FOUND','mx_found':False}
    contact = contacts[0]
    return {'email':contact['email'],'verification_score':0,'verification_status':'PUBLIC_SOURCE',
            'mx_found':False,'source_url':contact['source_url'],'observed_at':contact['observed_at'], 'source_quote':contact.get('evidence','')}


def send_cold_email(
    to_email: str,
    subject: str,
    body: str,
    attachment_path: Optional[str] = None
) -> Dict[str, Any]:
    """
    Strict safety gated email sender:
    - If DRY_RUN is true (default), logs and stores draft safely without sending.
    - If DRY_RUN is false, sends via Gmail SMTP SSL.
    """
    dry_run = os.getenv("DRY_RUN", "true").lower() == "true"
    smtp_user = os.getenv("GMAIL_SMTP_USER", "").strip()
    smtp_pass = os.getenv("GMAIL_SMTP_APP_PASSWORD", "").strip()

    if dry_run or not (smtp_user and smtp_pass):
        return {
            "status": "DRAFT_LOGGED",
            "message": "Dry Run Mode Active: Email draft saved safely in database. To send live emails, set DRY_RUN=false and configure GMAIL_SMTP_USER and GMAIL_SMTP_APP_PASSWORD in .env."
        }

    try:
        msg = MIMEMultipart()
        msg["From"] = smtp_user
        msg["To"] = to_email
        msg["Subject"] = subject
        msg.attach(MIMEText(body, "plain"))

        # Attach PDF Resume
        att_path = attachment_path or RESUME_PATH
        if os.path.exists(att_path):
            with open(att_path, "rb") as f:
                part = MIMEApplication(f.read(), Name=os.path.basename(att_path))
            part['Content-Disposition'] = f'attachment; filename="{os.path.basename(att_path)}"'
            msg.attach(part)

        # Gmail SSL port 465
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=15) as server:
            server.login(smtp_user, smtp_pass)
            server.send_message(msg)

        return {"status": "SENT", "message": f"Email successfully sent to {to_email}"}
    except Exception as e:
        return {"status": "FAILED", "message": f"SMTP Error: {str(e)}"}


def discover_and_draft_outreach_for_job(job_id: str) -> Dict[str, Any]:
    """Create an unsent draft only when both eligibility and a public email are supported."""
    from modules.candidate import load_candidate_profile
    from modules.opportunity_policy import assess_opportunity
    job=get_job_by_id(job_id)
    if not job: return {'status':'error','message':'Job not found'}
    assessment=assess_opportunity(job,load_candidate_profile())
    if assessment['status'] != 'ELIGIBLE': return {'status':'NEEDS_REVIEW','message':assessment['summary']}
    email=resolve_recruiter_email('',job['company'])
    if not email['email']: return {'status':'NO_PUBLIC_CONTACT','message':'No publicly sourced email is available.'}
    email_body = (
        f"Dear Hiring Team at {job['company']},\n\n"
        f"I am applying for the {job['title']} role at {job['company']}. I am a 2024 B.Tech graduate in Artificial Intelligence "
        f"(CGPA 8.87/10), based in Hyderabad and open to relocation.\n\n"
        "I build Generative AI applications end to end, and recently built and deployed three projects with live demos:\n"
        "1. Artha Lens (https://arthalens.web.app/): a LangGraph multi-agent equity research platform with 11 specialist agents, "
        "FAISS retrieval, multi-key request routing, and a Dockerized FastAPI backend on Google Cloud Run.\n"
        "2. Argus (https://argus-eda.web.app/): an AI data analyst that turns plain-English questions into AST-validated Pandas code "
        "executed in an isolated subprocess.\n"
        "3. Samvaad AI (https://samvaad-ai.web.app/): a Hindi-English chatbot using Gemma 4 E4B-IT fine-tuned with LoRA, with RAG "
        "over 173K+ verses using Qdrant and cross-encoder reranking.\n\n"
        "I also interned at Shodh AI and IBM SkillsBuild. My resume is attached, and my code is at https://github.com/Cdbrain108.\n"
        "I would welcome the chance to contribute and learn on your team. Thank you for your time.\n\n"
        "Best regards,\n"
        "Anuj Kesharwani\n"
        "+91 7440620031 | anujkeshari786@gmail.com\n"
        "https://linkedin.com/in/anuj-kesharwani-3a5245206"
    )
    record={'job_id':job_id,'company':job['company'],'recruiter_name':'Hiring team','recruiter_title':'Public company contact',
            'source_url':email['source_url'],'observed_at':email['observed_at'],'source_quote':email.get('source_quote',''),
            'email':email['email'],'verification_score':0,'verification_status':'PUBLIC_SOURCE','mx_found':False,
            'email_subject':f"Application for {job['title']} - Anuj Kesharwani",
            'email_body':email_body,
            'reason':f"Public email source: {email['source_url']}. Job source: {job['job_url']}", 'status':'DRAFT'}
    create_hr_outreach(record)
    return {'status':'DRAFT','company':job['company'],'email':email['email'],'verification_score':0}
