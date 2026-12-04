"""Synthetic Bengaluru/India fixtures for no-key replay and portfolio demo."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from aaroh.models import ProfileInput


def _iso_hours_ago(hours: float) -> str:
    dt = datetime.now(timezone.utc) - timedelta(hours=hours)
    return dt.replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _epoch_ms_hours_ago(hours: float) -> int:
    dt = datetime.now(timezone.utc) - timedelta(hours=hours)
    return int(dt.timestamp() * 1000)


SYNTHETIC_DEMO_PROFILE = ProfileInput(
    resume_text=(
        "Aarav Sharma (Synthetic Demo Candidate) - B.Tech AI & Data Science (2025)\n"
        "Skills: Python, FastAPI, LangGraph, MCP, RAG, PyTorch, SQL, PostgreSQL, Docker.\n"
        "Experience: 6-month AI Engineering Intern building FastAPI microservices and RAG evaluation pipelines "
        "with Python, Qdrant, and LangGraph state machines.\n"
        "Projects: Built an MCP-connected document verifier in Python with SQLite checkpoints and structured outputs."
    ),
    roles=["AI Engineer", "Associate AI Engineer", "GenAI Engineer", "ML Engineer"],
    skills=["Python", "FastAPI", "LangGraph", "MCP", "RAG", "PyTorch", "SQL", "Docker"],
    locations=["Bengaluru", "Bangalore", "India"],
    workplace="any",
    min_experience_years=0.0,
    max_experience_years=1.0,
    lookback_days=7,
    priority_hours=72,
    minimum_pay=800_000,
    currency="INR",
    boards=["greenhouse:aster-ai", "lever:kaveri-compute", "ashby:narmada-agents"],
    seed_domains=["aster.example", "kaveri-compute.example", "narmada-agents.example", "deccan-ml.example"],
    cloud_resume_explanation_opt_in=False,
)


def synthetic_tavily_search_results(query: str) -> list[dict]:
    """Return synthetic Bengaluru/India startup discovery leads without network calls."""
    q = (query or "").lower()
    leads = [
        {
            "title": "Aster AI Careers — Hiring Associate AI Engineer in Bengaluru",
            "url": "https://aster.example/careers",
            "content": "Aster AI (Bengaluru) builds enterprise retrieval systems. View our Greenhouse board at https://boards.greenhouse.io/aster-ai.",
            "score": 0.94,
            "published_date": _iso_hours_ago(18),
        },
        {
            "title": "Kaveri Compute Jobs — Junior GenAI & Python Roles (Bangalore)",
            "url": "https://kaveri-compute.example/careers",
            "content": "Kaveri Compute is hiring early-career GenAI engineers in Koramangala, Bengaluru. Open roles on Lever: https://jobs.lever.co/kaveri-compute.",
            "score": 0.91,
            "published_date": _iso_hours_ago(40),
        },
        {
            "title": "Narmada Agents — Agentic AI & MCP Startup in Bengaluru",
            "url": "https://narmada-agents.example/careers",
            "content": "Join Narmada Agents in Bengaluru. Apply via Ashby at https://jobs.ashbyhq.com/narmada-agents.",
            "score": 0.89,
            "published_date": _iso_hours_ago(60),
        },
        {
            "title": "Deccan ML Labs — Direct Official Careers Page (Bengaluru)",
            "url": "https://deccan-ml.example/careers",
            "content": "Deccan ML Labs is hiring Junior ML Engineers (0-1 years) in Indiranagar, Bengaluru.",
            "score": 0.84,
            "published_date": _iso_hours_ago(96),
        },
    ]
    if "hyderabad" in q:
        leads.append(
            {
                "title": "T-Hub AI Collective — Hyderabad Graduate AI Roles",
                "url": "https://aster.example/careers?utm_source=hyderabad_roundup",
                "content": "Aster AI also collaborates with teams across Bengaluru and Hyderabad.",
                "score": 0.72,
                "published_date": _iso_hours_ago(80),
            }
        )
    return leads


def synthetic_greenhouse_feeds() -> dict[str, dict]:
    return {
        "aster-ai": {
            "jobs": [
                {
                    "id": 1001,
                    "title": "Associate AI Engineer",
                    "company_name": "Aster AI",
                    "location": {"name": "Bengaluru, India (Hybrid)"},
                    "updated_at": _iso_hours_ago(14),
                    "first_published": _iso_hours_ago(20),
                    "absolute_url": "https://boards.greenhouse.io/aster-ai/jobs/1001",
                    "content": (
                        "<p>Aster AI is looking for an Associate AI Engineer (0-1 years experience, fresh graduates welcome) "
                        "in Bengaluru, India. Hybrid 3 days in office.</p>"
                        "<p>Required skills: Python, FastAPI, RAG, SQL, and Docker. Experience with LangGraph or MCP is a plus.</p>"
                        "<p>Compensation: INR 12,00,000 - 16,00,000 per year.</p>"
                    ),
                    "salaryRange": {"min": 1200000, "max": 1600000, "currency": "INR", "interval": "year"},
                },
                {
                    "id": 1002,
                    "title": "Staff ML Infrastructure Engineer",
                    "company_name": "Aster AI",
                    "location": {"name": "Bengaluru, India"},
                    "updated_at": _iso_hours_ago(30),
                    "first_published": _iso_hours_ago(30),
                    "absolute_url": "https://boards.greenhouse.io/aster-ai/jobs/1002",
                    "content": "<p>Minimum 6+ years of production Kubernetes, Go, and distributed training systems required.</p>",
                },
                {
                    "id": 1003,
                    "title": "AI Engineer",
                    "company_name": "Aster AI",
                    "location": {"name": "Remote - United States only"},
                    "updated_at": _iso_hours_ago(10),
                    "first_published": _iso_hours_ago(10),
                    "absolute_url": "https://boards.greenhouse.io/aster-ai/jobs/1003",
                    "content": "<p>Must be authorized to work and reside in the United States. Python and PyTorch.</p>",
                },
            ]
        }
    }


def synthetic_lever_feeds() -> dict[str, list[dict]]:
    return {
        "kaveri-compute": [
            {
                "id": "kav-ai-2026-01",
                "text": "Junior GenAI Engineer",
                "companyName": "Kaveri Compute",
                "createdAt": _epoch_ms_hours_ago(50),
                "workplaceType": "onsite",
                "categories": {"location": "Bengaluru, Karnataka", "allLocations": ["Bengaluru, Karnataka"]},
                "descriptionPlain": (
                    "Join Kaveri Compute in Koramangala, Bengaluru (On-site). "
                    "Ideal for 0-1 years experience or 2025 graduates. "
                    "Build agentic workflows with Python, LangGraph, FastAPI, and PostgreSQL. "
                    "Exposure to Kubernetes is nice to have."
                ),
                "salaryRange": {"min": 1000000, "max": 1400000, "currency": "INR", "interval": "year"},
                "applyUrl": "https://jobs.lever.co/kaveri-compute/kav-ai-2026-01/apply",
            },
            {
                "id": "kav-ai-2026-02",
                "text": "AI Engineer (Platform)",
                "companyName": "Kaveri Compute",
                "createdAt": _epoch_ms_hours_ago(120),
                "workplaceType": "remote",
                "categories": {"location": "Remote"},
                "descriptionPlain": (
                    "Build Python and RAG pipelines for developer tooling. "
                    "Remote role (country/timezone scope not specified in listing). "
                    "Experience level not stated; Kubernetes and PyTorch mentioned."
                ),
                "applyUrl": "https://jobs.lever.co/kaveri-compute/kav-ai-2026-02/apply",
            },
        ]
    }


def synthetic_ashby_feeds() -> dict[str, dict]:
    return {
        "narmada-agents": {
            "jobs": [
                {
                    "id": "narmada-mcp-01",
                    "title": "Graduate Agentic AI Engineer",
                    "isListed": True,
                    "location": "Bengaluru, India",
                    "workplaceType": "Hybrid",
                    "publishedAt": _iso_hours_ago(36),
                    "jobUrl": "https://jobs.ashbyhq.com/narmada-agents/narmada-mcp-01",
                    "applyUrl": "https://jobs.ashbyhq.com/narmada-agents/narmada-mcp-01/application",
                    "descriptionPlain": (
                        "Narmada Agents is hiring a Graduate Agentic AI Engineer in Bengaluru (0-1 years, freshers welcome). "
                        "You will build MCP servers, LangGraph multi-agent flows, and Python/FastAPI backends. "
                        "Docker and SQL experience helpful."
                    ),
                },
                {
                    "id": "narmada-unlisted-99",
                    "title": "Unlisted Internal Requisition",
                    "isListed": False,
                    "location": "Bengaluru, India",
                    "publishedAt": _iso_hours_ago(12),
                    "jobUrl": "https://jobs.ashbyhq.com/narmada-agents/narmada-unlisted-99",
                    "applyUrl": "https://jobs.ashbyhq.com/narmada-agents/narmada-unlisted-99/application",
                    "descriptionPlain": "Must never appear when isListed is False.",
                },
                {
                    "id": "narmada-remote-in",
                    "title": "ML Engineer (India Remote)",
                    "isListed": True,
                    "location": "Remote - India",
                    "workplaceType": "Remote",
                    "publishedAt": _iso_hours_ago(140),
                    "jobUrl": "https://jobs.ashbyhq.com/narmada-agents/narmada-remote-in",
                    "applyUrl": "https://jobs.ashbyhq.com/narmada-agents/narmada-remote-in/application",
                    "descriptionPlain": (
                        "Remote anywhere in India. 0-1 years experience in PyTorch, Python, and RAG evaluation. "
                        "Work closely with Bengaluru core team."
                    ),
                },
            ]
        }
    }


def synthetic_employer_pages() -> dict[str, str]:
    posted = _iso_hours_ago(48)[:10]
    return {
        "https://aster.example/careers": (
            "<html><head><title>Aster AI Careers</title></head><body>"
            "<h1>Aster AI Bengaluru Careers</h1>"
            "<p>Apply via our official Greenhouse board or contact recruiting.</p>"
            "<a href='https://aster.example/careers/contact'>Recruiting Contact</a>"
            "<a href='mailto:careers@aster.example'>careers@aster.example</a>"
            "</body></html>"
        ),
        "https://aster.example/careers/contact": (
            "<html><body><h1>Contact Aster AI Recruiting</h1>"
            "<p>Email <a href='mailto:careers@aster.example'>careers@aster.example</a> for Bengaluru engineering roles.</p>"
            "</body></html>"
        ),
        "https://kaveri-compute.example/careers": (
            "<html><body><h1>Kaveri Compute Careers</h1>"
            "<a href='mailto:hiring@kaveri-compute.example'>hiring@kaveri-compute.example</a>"
            "</body></html>"
        ),
        "https://narmada-agents.example/careers": (
            "<html><body><h1>Narmada Agents Careers</h1>"
            "<p>Direct inquiries: <a href='mailto:talent@narmada-agents.example'>talent@narmada-agents.example</a></p>"
            "</body></html>"
        ),
        "https://deccan-ml.example/careers": (
            f"""<html><head><script type="application/ld+json">
            {{
              "@context": "https://schema.org/",
              "@type": "JobPosting",
              "title": "Junior Machine Learning Engineer",
              "description": "Deccan ML Labs in Bengaluru seeks a 0-1 year ML Engineer skilled in Python, PyTorch, SQL, and Docker.",
              "datePosted": "{posted}",
              "hiringOrganization": {{"@type": "Organization", "name": "Deccan ML Labs", "sameAs": "https://deccan-ml.example"}},
              "jobLocation": {{"@type": "Place", "address": {{"@type": "PostalAddress", "addressLocality": "Bengaluru", "addressCountry": "IN"}}}},
              "employmentType": "FULL_TIME",
              "url": "https://deccan-ml.example/careers/jr-ml-01"
            }}
            </script></head><body><h1>Deccan ML Careers</h1>
            <a href="https://deccan-ml.example/careers/jr-ml-01">Junior Machine Learning Engineer</a>
            <a href="mailto:jobs@deccan-ml.example">jobs@deccan-ml.example</a>
            </body></html>"""
        ),
    }
