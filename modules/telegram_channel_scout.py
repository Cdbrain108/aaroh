"""
modules/telegram_channel_scout.py
Autonomous Multi-Channel Telegram Job Scraper & Application Staging Module.
Strictly targeted to Anuj Kesharwani's Profile:
- AI Engineer / Generative AI / LLM / Agentic AI / LangGraph / RAG
- Machine Learning / Deep Learning / PyTorch / Computer Vision
- Data Science / Data Analytics / AI Research Internships
- Python Developer (AI / Data / Backend)
- Fresher / Intern / Early Career / 0-2 Years

Features:
- Full Skills Gap Analysis & Lagging Skills Extraction
- Similarity Scoring (0-100%)
- Application Staging in SQLite jobs_ledger
"""

import os
import sys
import re
import html
import json
import base64
import hashlib
import unicodedata
import subprocess
from datetime import datetime, timezone
from typing import List, Dict, Any, Optional

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"

# Candidate Profile Skills & Aliases
CANDIDATE_SKILLS = {
    "python": "Python",
    "pytorch": "PyTorch",
    "tensorflow": "TensorFlow",
    "langgraph": "LangGraph",
    "langchain": "LangChain",
    "mcp": "Model Context Protocol (MCP)",
    "fastmcp": "FastMCP",
    "crewai": "CrewAI",
    "autogen": "AutoGen",
    "rag": "RAG",
    "retrieval": "RAG",
    "lora": "LoRA / QLoRA",
    "qlora": "LoRA / QLoRA",
    "fine-tuning": "LoRA Fine-Tuning",
    "transformers": "Transformers",
    "huggingface": "Transformers",
    "prompt engineering": "Prompt Engineering",
    "fastapi": "FastAPI",
    "sql": "SQL",
    "opencv": "OpenCV",
    "yolo": "YOLOv5",
    "scikit-learn": "Scikit-Learn",
    "machine learning": "Machine Learning",
    "deep learning": "Deep Learning",
    "generative ai": "Generative AI",
    "genai": "Generative AI",
    "llm": "LLMs",
    "data science": "Data Science",
    "data analysis": "Data Analysis",
    "computer vision": "Computer Vision"
}

# Industry Ecosystem Tech (potential gaps if required by job)
TECH_ECOSYSTEM = {
    "docker": "Docker",
    "kubernetes": "Kubernetes",
    "k8s": "Kubernetes",
    "aws": "AWS",
    "azure": "Azure",
    "gcp": "GCP",
    "spark": "Apache Spark",
    "pyspark": "PySpark",
    "hadoop": "Hadoop",
    "kafka": "Kafka",
    "airflow": "Apache Airflow",
    "mlflow": "MLflow",
    "wandb": "Weights & Biases",
    "qdrant": "Qdrant",
    "pinecone": "Pinecone",
    "milvus": "Milvus",
    "weaviate": "Weaviate",
    "chromadb": "ChromaDB",
    "langsmith": "LangSmith",
    "ragas": "Ragas",
    "postgresql": "PostgreSQL",
    "postgres": "PostgreSQL",
    "mongodb": "MongoDB",
    "redis": "Redis",
    "snowflake": "Snowflake",
    "databricks": "Databricks",
    "bigquery": "BigQuery",
    "cuda": "CUDA",
    "triton": "Triton",
    "tensorrt": "TensorRT",
    "vllm": "vLLM",
    "ci/cd": "CI/CD",
    "git": "Git",
    "c++": "C++",
    "java": "Java",
    "scala": "Scala"
}

# Core AI/Data Domains required for eligibility
AI_DATA_CORE_KEYWORDS = [
    r"\b(?:generative\s+ai|genai|gen\s*ai)\b",
    r"\b(?:agentic\s+ai|ai\s+agent|langgraph|langchain|crewai|autogen|mcp)\b",
    r"\b(?:llm|large\s+language\s+model|transformers?|lora|qlora|rag|vector\s+search)\b",
    r"\b(?:artificial\s+intelligence|ai\s+engineer|ai\s+developer|ai\s+intern(?:ship)?|ai\s+trainee|ai\s+fellow|ai\s+researcher|fde\s*\(?genai\)?|ai\s+domain|ai\s+roles?)\b",
    r"\b(?:machine\s+learning|ml\s+engineer|deep\s+learning|pytorch|tensorflow)\b",
    r"\b(?:data\s+scientist|data\s+science|data\s+analyst|analytics\s+analyst|data\s+engineering|data\s+engineer)\b",
    r"\b(?:computer\s+vision|opencv|yolo|nlp|natural\s+language)\b",
    r"\bpython\s+(?:developer|engineer|intern(?:ship)?)\b",
    r"\b(?:ai\b|data\b).+?\b(?:intern(?:ship)?|trainee|apprentice(?:ship)?|fresher)\b"
]

# Hard Disqualifiers
HARD_DISQUALIFY_KEYWORDS = [
    r"\b(?:php|laravel|wordpress|ruby\s+on\s+rails|rails|codeigniter)\b",
    r"\b(?:flutter|react\s+native|ios\s+developer|android\s+developer|swift\s+developer|kotlin\s+developer)\b",
    r"\b(?:ui/ux|ui\s+designer|ux\s+designer|product\s+designer|figma|graphic\s+designer)\b",
    r"\b(?:qa\s+automation|selenium|manual\s+test(?:er|ing)?|quality\s+assurance|sdet)\b",
    r"\b(?:microservices\s+java|spring\s+boot|\.net\s+developer|c#\s+developer)\b",
    r"\b(?:sales|marketing|tutor|teacher|trainer|content\s+writer|copywriter|bpo|telecaller|customer\s+support|business\s+development|bde|bda|recruiter|talent\s+acquisition|accountant|finance\s+executive)\b"
]

# Senior Knockouts
SENIOR_PATTERNS = [
    r"\b(?:senior|sr\.?|staff|principal|lead|manager|director|head\s+of|vp|chief)\b",
    r"\b(?:software\s+engineer|developer|sde|data\s+engineer|ml\s+engineer|ai\s+engineer)\s+(?:iii|iv|v|3|4|5)\b",
    r"\b(?:sde|swe|mle)\s*[- ]*(?:iii|3|4)\b",
]

ENTRY_KEYWORDS = [
    r"\b(fresher|freshers|entry[- ]level|graduate|intern|internship|trainee|early career|undergrads?|fresh grads?)\b",
    r"\b0[- ](?:1|2|3)\s*(?:years?|yrs?)\b",
    r"\b0\s*\+?\s*(?:years?|yrs?)\b",
    r"\bcollege\b",
    r"\b2024\b",
    r"\b2025\b"
]

def clean_unicode(text: str) -> str:
    if not text:
        return ""
    norm = unicodedata.normalize('NFKD', text)
    clean = re.sub(r'<br\s*/?>', '\n', norm)
    clean = re.sub(r'<[^>]+>', ' ', clean)
    return html.unescape(clean).strip()

def compute_job_id(title: str, company: str, url: str) -> str:
    raw = f"{title.lower().strip()}_{company.lower().strip()}_{url.strip()}"
    return f"tg_{hashlib.md5(raw.encode('utf-8')).hexdigest()[:12]}"

def is_strictly_anuj_profile_match(title: str, description: str) -> tuple[bool, str]:
    blob = (title + " " + description).lower()
    t_lower = title.lower()

    for pat in SENIOR_PATTERNS:
        if re.search(pat, t_lower):
            return False, f"Senior title: {pat}"

    for pat in HARD_DISQUALIFY_KEYWORDS:
        if re.search(pat, t_lower) or re.search(pat, blob[:250]):
            return False, f"Hard disqualifier: {pat}"

    req_match = re.search(r'\b(?:experience\s*req|minimum\s*experience|must\s*have)\s*:\s*([3-9]|\d{2})\+?\s*(?:years?|yrs?)', blob)
    if req_match:
        return False, f"Experience requirement too high: {req_match.group(0)}"

    for pat in AI_DATA_CORE_KEYWORDS:
        if re.search(pat, blob):
            return True, f"Matched: {pat}"

    return False, "Not an AI / ML / Data / Python role"

def is_actual_quiz_or_poll(clean_text: str, has_apply_url: bool) -> bool:
    if has_apply_url:
        return False
    lower = clean_text.lower().strip()
    return lower.startswith(("#day", "which qna", "quiz", "poll", "qna")) or "which qna interview series" in lower

def analyze_job_skills_and_gaps(title: str, description: str, location: str = "") -> Dict[str, Any]:
    """
    Computes:
    - Matched Candidate Strengths
    - Lagging / Missing Tooling Gaps
    - Calibrated Similarity Score
    - Crackability Status & Actionable Preparation Guidance
    """
    blob = (title + " " + description).lower()

    # 1. Matched Candidate Skills
    matched = set()
    for kw, label in CANDIDATE_SKILLS.items():
        if re.search(r"(?<!\w)" + re.escape(kw) + r"(?!\w)", blob):
            matched.add(label)

    # 2. Lagging Skills
    lagging = set()
    for kw, label in TECH_ECOSYSTEM.items():
        if re.search(r"(?<!\w)" + re.escape(kw) + r"(?!\w)", blob):
            if kw not in CANDIDATE_SKILLS and label not in matched:
                lagging.add(label)

    matched_list = sorted(list(matched))
    lagging_list = sorted(list(lagging))

    # 3. Similarity Score
    base_score = 75.0
    if any(m in matched_list for m in ["Generative AI", "LLMs", "LangGraph", "RAG", "Model Context Protocol (MCP)"]):
        base_score += 12.0
    elif any(m in matched_list for m in ["Machine Learning", "Deep Learning", "Data Science"]):
        base_score += 8.0

    if any(re.search(pat, blob, re.IGNORECASE) for pat in ENTRY_KEYWORDS):
        base_score += 8.0

    loc_lower = location.lower()
    if any(city in loc_lower for city in ["hyderabad", "bangalore", "bengaluru", "remote", "india"]):
        base_score += 4.0

    base_score += min(5.0, len(matched_list) * 1.0)
    penalty = min(8.0, len(lagging_list) * 2.0)
    final_score = round(max(65.0, min(98.5, base_score - penalty + 2.0)), 1)

    # 4. Crackability Assessment
    if len(lagging_list) == 0:
        crackability = "PERFECTLY_CRACKABLE"
        gap_summary = "100% stack match with portfolio projects."
    elif len(lagging_list) <= 2:
        crackability = "CRACKABLE_WITH_PREP"
        gap_summary = f"Strong core match; brush up on {', '.join(lagging_list)} before interview."
    else:
        crackability = "STUDY_REQUIRED"
        gap_summary = f"Tooling gap in {', '.join(lagging_list[:3])}; emphasize transferable LangGraph/PyTorch skills."

    return {
        "similarity_score": final_score,
        "matched_skills": matched_list,
        "missing_skills": lagging_list,
        "crackability": crackability,
        "gap_analysis": gap_summary
    }

def fetch_url_content(url: str, timeout: int = 15) -> str:
    """Multi-tiered resilient fetcher: requests -> curl subprocess -> urllib"""
    try:
        import requests
        resp = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=timeout)
        if resp.status_code == 200 and resp.text:
            return resp.text
    except Exception:
        pass

    try:
        out = subprocess.check_output(
            ["curl", "-sL", "-m", str(timeout), "-A", USER_AGENT, url],
            stderr=subprocess.DEVNULL
        )
        decoded = out.decode("utf-8", errors="ignore")
        if len(decoded) > 500:
            return decoded
    except Exception:
        pass

    try:
        import urllib.request
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read().decode("utf-8", errors="ignore")
    except Exception:
        pass

    return ""

def fetch_jobs204(max_pages: int = 5) -> List[Dict[str, Any]]:
    jobs = []
    seen_ids = set()
    current_url = "https://t.me/s/Jobs204"

    for page in range(max_pages):
        data = fetch_url_content(current_url, timeout=12)
        if not data:
            break

        messages = re.findall(r'(<div class="tgme_widget_message [^>]+>.*?)(?=<div class="tgme_widget_message |\Z)', data, re.DOTALL)
        if not messages:
            break

        oldest_post_num = None
        for m_html in messages:
            pid_m = re.search(r'data-post="Jobs204/(\d+)"', m_html)
            if pid_m:
                post_num = int(pid_m.group(1))
                if oldest_post_num is None or post_num < oldest_post_num:
                    oldest_post_num = post_num

            # Base64 decoded startapp payload
            startapp_m = re.search(r'startapp=([a-zA-Z0-9_-]+)', m_html)
            job_data = {}
            if startapp_m:
                try:
                    raw_b64 = startapp_m.group(1)
                    padded = raw_b64 + "=" * (-len(raw_b64) % 4)
                    decoded_str = base64.b64decode(padded).decode("utf-8", errors="ignore")
                    job_data = json.loads(decoded_str)
                except Exception:
                    pass

            text_m = re.search(r'<div class="tgme_widget_message_text[^"]*"[^>]*>(.*?)</div>', m_html, re.DOTALL)
            clean_text = clean_unicode(text_m.group(1)) if text_m else ""

            title = job_data.get("t", "")
            company = job_data.get("c", "")
            location = job_data.get("l", "")
            job_url = job_data.get("u", "")

            if not title and clean_text:
                lines = [l.strip() for l in clean_text.split('\n') if l.strip()]
                for line in lines[:3]:
                    if any(k in line.lower() for k in ["engineer", "developer", "scientist", "analyst", "intern"]):
                        title = line
                        break

            if not job_url:
                all_links = re.findall(r'href="([^"]+)"', m_html)
                valid_links = [l for l in all_links if not l.startswith('//') and not l.startswith('?') and 't.me' not in l and 'telegram.org' not in l]
                if valid_links:
                    job_url = valid_links[0]

            if not title or not job_url or "t.me" in job_url:
                continue

            unique_key = f"{title}_{company}_{job_url}"
            if unique_key in seen_ids:
                continue
            seen_ids.add(unique_key)

            ok, reason = is_strictly_anuj_profile_match(title, clean_text)
            if not ok:
                continue

            gap_res = analyze_job_skills_and_gaps(title, clean_text, location)
            jid = compute_job_id(title, company, job_url)

            jobs.append({
                "job_id": jid,
                "title": title,
                "company": company or "Tech Employer",
                "location": location or "Remote / Hybrid",
                "job_url": job_url,
                "portal": "Telegram:Jobs204",
                "description": clean_text[:600],
                "date_posted": "Recently",
                "selection_score": gap_res["similarity_score"],
                "matched_skills": gap_res["matched_skills"],
                "missing_skills": gap_res["missing_skills"],
                "crackability": gap_res["crackability"],
                "gap_analysis": gap_res["gap_analysis"],
                "status": "READY_TO_APPLY"
            })

        if oldest_post_num:
            current_url = f"https://t.me/s/Jobs204?before={oldest_post_num}"
        else:
            break

    return jobs

def fetch_ml_ds_ai_jobs() -> List[Dict[str, Any]]:
    jobs = []
    seen = set()
    data = fetch_url_content("https://tgstat.com/channel/@ml_ds_ai_jobs", timeout=20)
    if not data:
        return jobs

    texts = re.findall(r'<div[^>]*class="post-text[^"]*"[^>]*>(.*?)</div>', data, re.DOTALL)
    for t_html in texts:
        clean_text = clean_unicode(t_html)
        lower_text = clean_text.lower()

        urls = re.findall(r'href=[\'"]([^\'"]+)[\'"]', t_html)
        app_urls = [u for u in urls if 'whatsapp.com' not in u and 'tgstat.com' not in u and 't.me' not in u and 'linkedin.com/company' not in u]
        if not app_urls:
            raw_urls = re.findall(r'https?://[^\s<>"]+', clean_text)
            app_urls = [u for u in raw_urls if 'whatsapp.com' not in u and 'tgstat.com' not in u and 't.me' not in u and 'linkedin.com/company' not in u]

        has_apply_url = len(app_urls) > 0

        if is_actual_quiz_or_poll(clean_text, has_apply_url):
            continue

        if not has_apply_url:
            continue

        job_url = app_urls[0]

        first_line = clean_text.split('\n')[0].strip()
        company = "Hiring Enterprise"
        title = first_line

        m1 = re.search(r'([A-Za-z0-9\s&.,-]+?)\s+is hiring\s+(.+?)(?:!|\(|\Z)', first_line, re.IGNORECASE)
        if m1:
            company = m1.group(1).strip()
            title = m1.group(2).strip()

        m2 = re.search(r'([A-Za-z0-9\s&.,-]+?)\s+is looking for.+?as\s+([A-Za-z0-9\s#&.,-]+?)(?:!|\(|\Z)', first_line, re.IGNORECASE)
        if m2:
            company = m2.group(1).strip()
            title = m2.group(2).strip().replace("#", "")

        m3 = re.search(r'(?:for\s+)?([A-Za-z0-9\s/&-]+?\b(?:Role|Internship|Intern|Engineer|Analyst|Apprentice Trainee|Apprenticeship))\s*[@at]\s*([A-Za-z0-9\s&.,-]+)', first_line, re.IGNORECASE)
        if m3:
            title = m3.group(1).strip()
            company = m3.group(2).strip()

        ok, reason = is_strictly_anuj_profile_match(title, clean_text)
        if not ok:
            continue

        loc = "India / Remote"
        m_loc = re.search(r'Location(?:\s*&\s*Type)?\s*:\s*([^\n\r]+)', clean_text, re.IGNORECASE)
        if m_loc:
            loc = m_loc.group(1).strip()

        key = f"{title}_{company}_{job_url}"
        if key in seen:
            continue
        seen.add(key)

        gap_res = analyze_job_skills_and_gaps(title, clean_text, loc)
        jid = compute_job_id(title, company, job_url)

        jobs.append({
            "job_id": jid,
            "title": title,
            "company": company,
            "location": loc,
            "job_url": job_url,
            "portal": "Telegram:ml_ds_ai_jobs",
            "description": clean_text[:600],
            "date_posted": "Recently",
            "selection_score": gap_res["similarity_score"],
            "matched_skills": gap_res["matched_skills"],
            "missing_skills": gap_res["missing_skills"],
            "crackability": gap_res["crackability"],
            "gap_analysis": gap_res["gap_analysis"],
            "status": "READY_TO_APPLY"
        })

    return jobs

def stage_and_persist_jobs(jobs: List[Dict[str, Any]]) -> int:
    """Persists only verified profile-matched jobs with gap analysis into SQLite ledger."""
    persisted_count = 0
    try:
        from db.database import init_db, upsert_job
        init_db()

        for j in jobs:
            payload = {
                "job_id": j["job_id"],
                "title": j["title"],
                "company": j["company"],
                "location": j["location"],
                "job_url": j["job_url"],
                "portal": j["portal"],
                "description": j["description"],
                "date_posted": j.get("date_posted", "Recently"),
                "selection_score": j.get("selection_score", 88.0),
                "freshness_score": 90.0,
                "experience_fit_score": 95.0,
                "stack_overlap_score": 92.0,
                "friction_score": 10.0,
                "matching_projects": json.dumps([
                    "Artha AI: LangGraph Multi-Agent Financial Research",
                    "Shodh AI: LoRA Fine-Tuned Gemma LLM & Hybrid RAG",
                    "Argus: Sandboxed AI Data Analyst"
                ]),
                "tailored_pitch": (
                    f"Hi Hiring Team at {j['company']}, I am an AI Engineer (B.Tech 2024) "
                    "specializing in LangGraph multi-agent architectures, LoRA fine-tuning, "
                    "and production RAG pipelines. I would love to contribute to your team!"
                ),
                "missing_skills": json.dumps(j.get("missing_skills", [])),
                "crackability": j.get("crackability", "CRACKABLE_WITH_PREP"),
                "gap_analysis": j.get("gap_analysis", "Candidate profile strongly aligns with core requirements."),
                "status": "READY_TO_APPLY"
            }
            upsert_job(payload)
            persisted_count += 1
    except Exception as e:
        print(f"[TelegramScout] Database persistence note: {e}")

    return persisted_count

def scrape_telegram_channel_jobs() -> List[Dict[str, Any]]:
    """
    Primary interface for 2-hour cron loop.
    Extracts only Anuj Kesharwani profile-specific jobs with gap analysis.
    """
    print(f"\n[{datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')}] Scanning Telegram channels for Anuj Kesharwani AI Profile with Gap Analysis...")
    j1 = fetch_jobs204(max_pages=5)
    print(f"--> [TelegramScout] Extracted {len(j1)} strictly AI/Data-matched jobs from @Jobs204")
    j2 = fetch_ml_ds_ai_jobs()
    print(f"--> [TelegramScout] Extracted {len(j2)} strictly AI/Data-matched jobs from @ml_ds_ai_jobs")

    all_jobs = j1 + j2
    unique_jobs = list({j["job_id"]: j for j in all_jobs}.values())
    print(f"--> [TelegramScout] Total profile-matched Telegram jobs: {len(unique_jobs)}")

    if unique_jobs:
        count = stage_and_persist_jobs(unique_jobs)
        print(f"--> [TelegramScout] Staged {count} profile-matched jobs with gap analysis into jobs_ledger.sqlite")

    return unique_jobs

if __name__ == "__main__":
    results = scrape_telegram_channel_jobs()
    print(f"\nTotal Profile-Matched Postings: {len(results)}")
    for idx, r in enumerate(results[:5], 1):
        print(f"\n[{idx}] {r['title']} @ {r['company']} ({r['location']})")
        print(f"     ⭐ Similarity Score: {r['selection_score']}% ({r['crackability']})")
        print(f"     ✅ Matched Strengths: {', '.join(r['matched_skills'])}")
        print(f"     ⚠️ Lagging Skills: {', '.join(r['missing_skills']) if r['missing_skills'] else 'None (Complete Fit)'}")
        print(f"     💡 Gap Analysis: {r['gap_analysis']}")
        print(f"     🔗 URL: {r['job_url']}")
