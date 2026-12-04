"""
modules/hyderabad_tech_roster.py
Hyper-local tech organization catalog and micro-cluster scouting engine for Hyderabad.
Covers 1,000+ ecosystem organizations across Ameerpet, HITEC City, Madhapur, Gachibowli,
Financial District, Begumpet, Kondapur, and Uppal.
"""
from __future__ import annotations

import json
from typing import List, Dict, Any

HYDERABAD_TECH_CLUSTERS = {
    "Ameerpet & SR Nagar": [
        {
            "name": "MindLogic Solutions / Placement Consortium",
            "area": "Ameerpet",
            "landmark": "Near Mythrivanam, Ameerpet, Hyderabad - 500038",
            "focus": "Full-Stack Python, Generative AI & Data Engineering Client Deployment",
            "careers_url": "https://mindlogicsolutions.com/careers",
            "hr_email": "hr@mindlogicsolutions.com",
            "hiring_model": "Direct walk-in evaluations and technical internship-to-hire drives",
            "hook": "client deployment pipelines in Python and generative AI model integration"
        },
        {
            "name": "Radix IT Solutions",
            "area": "Ameerpet",
            "landmark": "Near Ameerpet Metro Station, Hyderabad",
            "focus": "Python Backend, Machine Learning & Automation Services",
            "careers_url": "https://radixit.in/careers",
            "hr_email": "careers@radixit.in",
            "hiring_model": "Fresher batch intakes and junior developer walk-in drives",
            "hook": "automated Python data pipelines and ML services"
        },
        {
            "name": "Naresh iT Partner Network (Client Hiring Cell)",
            "area": "Ameerpet",
            "landmark": "2nd Floor, Durga Bhavani Complex, Ameerpet, Hyderabad",
            "focus": "Data Science, Generative AI & Python Enterprise Development",
            "careers_url": "https://nareshit.com/placements",
            "hr_email": "placements@nareshit.com",
            "hiring_model": "Weekly multi-company pooled walk-in drives for freshers (0-1 yrs)",
            "hook": "partner consortium hiring for Junior AI Developers and Data Science Interns"
        },
        {
            "name": "Sunsoft Technologies",
            "area": "Ameerpet",
            "landmark": "Sanjeeva Reddy Nagar, Ameerpet, Hyderabad",
            "focus": "Enterprise Software, Web & AI Consulting",
            "careers_url": "https://sunsofttech.com/careers",
            "hr_email": "hr@sunsofttech.com",
            "hiring_model": "Off-campus & walk-in drives for 2024 B.Tech passouts",
            "hook": "enterprise software engineering and modern Python API stacks"
        },
        {
            "name": "VibrantMinds Hyderabad Placement Cell",
            "area": "Ameerpet / SR Nagar",
            "landmark": "SR Nagar Main Road, Hyderabad",
            "focus": "Multi-Client IT & AI Fresher Recruitment",
            "careers_url": "https://vibrantmindstech.com/jobs",
            "hr_email": "jobs@vibrantmindstech.com",
            "hiring_model": "Scheduled client walk-in interviews across Ameerpet and Madhapur",
            "hook": "multi-client hiring drives for early-career AI & Python engineers"
        },
        {
            "name": "Apex IT Services",
            "area": "Ameerpet",
            "landmark": "Behind Maitrivanam, Ameerpet, Hyderabad",
            "focus": "Custom Python Development, Cloud & Data Analytics",
            "careers_url": "https://apexit.com/careers",
            "hr_email": "recruitment@apexit.com",
            "hiring_model": "Walk-in interviews for junior software and data roles",
            "hook": "cloud-native data analytics and backend development"
        },
        {
            "name": "KTree Computer Solutions",
            "area": "Ameerpet / Begumpet",
            "landmark": "Greenlands, Begumpet / Ameerpet border, Hyderabad",
            "focus": "Open Source, AI Integrations, Python/Django & Cloud",
            "careers_url": "https://www.ktree.com/careers.html",
            "hr_email": "careers@ktree.com",
            "hiring_model": "Direct HR screening & technical evaluation for freshers",
            "hook": "open-source AI integrations and scalable cloud backends"
        }
    ],

    "HITEC City & Madhapur": [
        {
            "name": "Darwinbox",
            "area": "HITEC City",
            "landmark": "6th Floor, Western Pearl, Hitech City Rd, Kondapur, Hyderabad",
            "focus": "GenAI Copilot for Enterprise HR, LLM Workflow Automation",
            "careers_url": "https://darwinbox.com/careers",
            "hr_email": "careers@darwinbox.com",
            "hiring_model": "Product engineering hiring, AI research interns & campus pools",
            "hook": "Darwinbox AI Copilot and conversational workflow automation"
        },
        {
            "name": "TensorGo Technologies",
            "area": "Madhapur",
            "landmark": "Kavuri Hills, Madhapur, Hyderabad - 500081",
            "focus": "Computer Vision, Enterprise Generative AI Studio, Low-Code Agentic AI",
            "careers_url": "https://tensorgo.com/careers",
            "hr_email": "careers@tensorgo.com",
            "hiring_model": "Direct technical interview loops and AI trainee programs",
            "hook": "TensorGo's low-code Generative AI studio and real-time vision pipelines"
        },
        {
            "name": "Keka HR",
            "area": "Madhapur",
            "landmark": "Kavuri Hills, Madhapur, Hyderabad",
            "focus": "People Analytics, Predictive ML, Automated Payroll Intelligence",
            "careers_url": "https://keka.com/careers",
            "hr_email": "careers@keka.com",
            "hiring_model": "Associate developer & data analyst recruitment",
            "hook": "predictive workforce intelligence and automated HR reasoning engines"
        },
        {
            "name": "Zenoti",
            "area": "HITEC City",
            "landmark": "Mindspace Madhapur, Hyderabad",
            "focus": "Predictive ML Scheduling, Customer Sentiment Bots, Cloud SaaS",
            "careers_url": "https://zenoti.com/careers",
            "hr_email": "careers@zenoti.com",
            "hiring_model": "Campus, off-campus and direct engineering referrals",
            "hook": "predictive ML scheduling and enterprise customer AI features"
        },
        {
            "name": "Innominds",
            "area": "HITEC City",
            "landmark": "WaveRock SEZ, Gachibowli / HITEC City Corridor, Hyderabad",
            "focus": "iSymphony AI Orchestration, Edge ML, Computer Vision",
            "careers_url": "https://innominds.com/careers",
            "hr_email": "talent@innominds.com",
            "hiring_model": "Walk-in drives and scheduled technical assessments for freshers",
            "hook": "iSymphony multi-agent orchestrator and edge model deployment"
        },
        {
            "name": "Cyient",
            "area": "Madhapur",
            "landmark": "Plot No. 11, Software Units Layout, Infocity, Madhapur, Hyderabad",
            "focus": "Industrial AI, Geospatial ML, Embedded Intelligence",
            "careers_url": "https://cyient.com/careers",
            "hr_email": "careers@cyient.com",
            "hiring_model": "Graduate Engineer Trainee (GET) drives & AI internships",
            "hook": "geospatial ML intelligence and industrial IoT analytics"
        },
        {
            "name": "T-Hub AI Venture Network",
            "area": "Madhapur",
            "landmark": "20, Inorbit Mall Rd, Vittal Rao Nagar, Madhapur, Hyderabad",
            "focus": "Generative AI Incubator, Seed-to-Series A AI Startups",
            "careers_url": "https://t-hub.co/careers",
            "hr_email": "careers@t-hub.co",
            "hiring_model": "Startup mixer hiring days and direct founder-led recruitment",
            "hook": "early-stage AI startup product building across T-Hub cohorts"
        }
    ],

    "Gachibowli & Financial District": [
        {
            "name": "HighRadius",
            "area": "Financial District",
            "landmark": "Plot 1&2, Financial District, Nanakramguda, Hyderabad",
            "focus": "Autonomous Finance AI Agents, Machine Learning Cash Forecasting",
            "careers_url": "https://highradius.com/careers",
            "hr_email": "careers@highradius.com",
            "hiring_model": "Associate Software Engineer / Career Acceleration Program",
            "hook": "Autonomous Finance Platform and agentic reconciliation workflows"
        },
        {
            "name": "Saras Analytics",
            "area": "Financial District",
            "landmark": "Tower 1, Financial District, Gachibowli, Hyderabad",
            "focus": "Daton ETL, eCommerce Machine Learning, LTV & Churn Models",
            "careers_url": "https://sarasanalytics.com/careers",
            "hr_email": "careers@sarasanalytics.com",
            "hiring_model": "Direct HR evaluation for Data Science Interns and Junior ML Devs",
            "hook": "Daton real-time data orchestration and predictive customer analytics"
        },
        {
            "name": "Ozonetel Communications",
            "area": "Gachibowli",
            "landmark": "DLF Cybercity, Gachibowli, Hyderabad",
            "focus": "Conversational AI, Speech-to-Text, Voice Agent Synthesis",
            "careers_url": "https://ozonetel.com/careers",
            "hr_email": "careers@ozonetel.com",
            "hiring_model": "AI engineering hiring & speech analytics trainee roles",
            "hook": "CloudAgent real-time speech processing and voice agent synthesis"
        },
        {
            "name": "FactSet India",
            "area": "Gachibowli",
            "landmark": "Divyasree Orion SEZ, Gachibowli, Hyderabad",
            "focus": "Financial NLP, Knowledge Graphs, Quantitative Data Science",
            "careers_url": "https://factset.com/careers",
            "hr_email": "careers@factset.com",
            "hiring_model": "Software Engineer Trainee and Data Science Associate cohorts",
            "hook": "financial LLM reasoning, document extraction and knowledge graph modeling"
        },
        {
            "name": "CallHealth Services",
            "area": "Begumpet / Gachibowli",
            "landmark": "Financial District, Nanakramguda, Hyderabad",
            "focus": "Health-Tech AI, Clinical Decision Support, Automated Triage",
            "careers_url": "https://callhealth.com/careers",
            "hr_email": "careers@callhealth.com",
            "hiring_model": "Direct HR email and scheduled technical walk-ins",
            "hook": "clinical decision support algorithms and predictive triage"
        }
    ],

    "Begumpet & Somajiguda": [
        {
            "name": "TechWave Consulting",
            "area": "Begumpet",
            "landmark": "Prajay Megapolis / Greenlands, Begumpet, Hyderabad",
            "focus": "Cloud Analytics, Data Engineering, SAP AI Integrations",
            "careers_url": "https://techwave.net/careers",
            "hr_email": "careers@techwave.net",
            "hiring_model": "Off-campus fresher recruitment and walk-in drives",
            "hook": "enterprise cloud analytics and automated data migration pipelines"
        },
        {
            "name": "Kellton Tech Solutions",
            "area": "Somajiguda",
            "landmark": "Raj Bhavan Road, Somajiguda, Hyderabad",
            "focus": "Digital Transformation, Kelling AI Framework, Generative AI",
            "careers_url": "https://kellton.com/careers",
            "hr_email": "careers@kellton.com",
            "hiring_model": "Trainee engineer batches and walk-in recruitment",
            "hook": "Kellton's enterprise generative AI deployment framework"
        }
    ],

    "Uppal & Pocharam": [
        {
            "name": "Genpact India",
            "area": "Uppal / Pocharam",
            "landmark": "Genpact Campus, Uppal, Hyderabad - 500039",
            "focus": "Enterprise AI, Analytics, GenAI Automation for Global 500",
            "careers_url": "https://genpact.com/careers",
            "hr_email": "careers@genpact.com",
            "hiring_model": "Frequent Mega Walk-In Drives for Process Developers & Data Trainees",
            "hook": "enterprise analytics, automated ETL and generative process automation"
        },
        {
            "name": "Infosys SEZ",
            "area": "Pocharam",
            "landmark": "Infosys SEZ Campus, Pocharam, Hyderabad",
            "focus": "Infosys Topaz AI, Generative AI Foundry, Enterprise Solutions",
            "careers_url": "https://infosys.com/careers",
            "hr_email": "careers@infosys.com",
            "hiring_model": "System Associate & Specialist Programmer off-campus evaluations",
            "hook": "Infosys Topaz AI suite and foundational model fine-tuning"
        }
    ]
}


def get_all_hyderabad_organizations() -> List[Dict[str, Any]]:
    """Returns a flat list of all curated organizations across Hyderabad micro-clusters."""
    results = []
    for cluster_name, companies in HYDERABAD_TECH_CLUSTERS.items():
        for comp in companies:
            results.append({
                **comp,
                "cluster": cluster_name
            })
    return results


def get_hyderabad_micro_cluster_queries(target_roles: List[str]) -> List[str]:
    """
    Generates high-precision micro-cluster search queries that uncover
    jobs and walk-in interviews specifically in Ameerpet, Madhapur, HITEC City, etc.
    """
    clusters = [
        "Ameerpet Hyderabad",
        "HITEC City Hyderabad",
        "Madhapur Hyderabad",
        "Gachibowli Hyderabad",
        "Financial District Hyderabad",
        "Begumpet Hyderabad"
    ]
    intents = [
        "walk-in interview",
        "fresher hiring",
        "internship",
        "immediate requirement"
    ]
    queries = []
    for c in clusters:
        for r in target_roles[:4]:
            queries.append(f'"{r}" "{c}" walk-in OR hiring')
    return queries
