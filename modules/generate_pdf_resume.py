import os
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle
from reportlab.lib import colors

def generate_sample_resume(output_path: str):
    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
    doc = SimpleDocTemplate(
        output_path,
        pagesize=letter,
        rightMargin=40,
        leftMargin=40,
        topMargin=36,
        bottomMargin=36
    )

    styles = getSampleStyleSheet()
    primary_color = colors.HexColor("#1e293b")
    accent_color = colors.HexColor("#2563eb")
    text_color = colors.HexColor("#334155")

    title_style = ParagraphStyle(
        'DocTitle',
        parent=styles['Normal'],
        fontName='Helvetica-Bold',
        fontSize=20,
        leading=24,
        textColor=primary_color,
        alignment=0
    )
    
    subtitle_style = ParagraphStyle(
        'DocSubtitle',
        parent=styles['Normal'],
        fontName='Helvetica',
        fontSize=11,
        leading=15,
        textColor=accent_color
    )
    
    section_head_style = ParagraphStyle(
        'SectionHead',
        parent=styles['Normal'],
        fontName='Helvetica-Bold',
        fontSize=12,
        leading=16,
        textColor=primary_color,
        spaceBefore=10,
        spaceAfter=4
    )
    
    body_style = ParagraphStyle(
        'DocBody',
        parent=styles['Normal'],
        fontName='Helvetica',
        fontSize=9.5,
        leading=13.5,
        textColor=text_color
    )
    
    bold_body_style = ParagraphStyle(
        'DocBoldBody',
        parent=styles['Normal'],
        fontName='Helvetica-Bold',
        fontSize=9.5,
        leading=13.5,
        textColor=primary_color
    )

    story = []

    # Header
    story.append(Paragraph("ARJUN SHARMA", title_style))
    story.append(Paragraph("Generative AI & Agentic Systems Engineer | Bengaluru, India", subtitle_style))
    story.append(Paragraph("Email: arjun.sharma.agentic@gmail.com | Phone: +91 98765 43210 | GitHub: github.com/arjunsharma-ai | LinkedIn: linkedin.com/in/arjun-sharma-agentic", body_style))
    story.append(Spacer(1, 10))

    # Divider line
    story.append(Table([[""]], colWidths=[532], rowHeights=[2], style=TableStyle([
        ('BACKGROUND', (0,0), (-1,-1), accent_color),
        ('BOTTOMPADDING', (0,0), (-1,-1), 0),
        ('TOPPADDING', (0,0), (-1,-1), 0),
    ])))
    story.append(Spacer(1, 8))

    # Summary
    story.append(Paragraph("PROFESSIONAL SUMMARY", section_head_style))
    story.append(Paragraph(
        "Innovative AI Engineer with 2+ years of hands-on experience designing and deploying autonomous LLM multi-agent systems, "
        "hybrid Graph RAG architectures, and model orchestration pipelines using PydanticAI, LangGraph, FastMCP, and Playwright. "
        "Proven expertise in fine-tuning embeddings, minimizing hallucination via schema-driven extraction, and building automated DOM-level workflows.",
        body_style
    ))
    story.append(Spacer(1, 8))

    # Core Skills
    story.append(Paragraph("CORE TECHNICAL SKILLS", section_head_style))
    skills_text = (
        "<b>Languages & Frameworks:</b> Python, PyTorch, FastAPI, Pydantic, SQL, TypeScript, Bash<br/>"
        "<b>Agentic & LLM Tooling:</b> PydanticAI, LangGraph, CrewAI, FastMCP, LiteLLM, OpenAI API, Azure AI Foundry, Hugging Face<br/>"
        "<b>Vector Databases & RAG:</b> ChromaDB, FAISS, Hybrid Dense/Sparse Retrieval, Knowledge Graphs, Re-ranking<br/>"
        "<b>Automation & Cloud:</b> Playwright, Docker, GitHub Actions, AWS EC2, GCP e2-micro, SQLite, PostgreSQL, Redis"
    )
    story.append(Paragraph(skills_text, body_style))
    story.append(Spacer(1, 8))

    # Portfolio Projects
    story.append(Paragraph("FEATURED KEY PROJECTS", section_head_style))
    
    # Project 1
    story.append(Paragraph("<b>AutoApply-MCP: Autonomous Job Discovery & Live DOM Application Agent</b>", bold_body_style))
    story.append(Paragraph("<i>Tech: FastMCP, Playwright, PydanticAI, FastAPI, SQLite, Python-Jobspy</i>", body_style))
    story.append(Paragraph(
        "• Built an autonomous browser agent that injects custom JavaScript DOM distillers into complex multi-step ATS modal workflows (Greenhouse, Lever, Workday) with 94% submission success.<br/>"
        "• Implemented 4-factor Selection Probability scoring evaluating first-mover freshness, ATS friction, and project-to-stack alignment with sub-second ranking latency.",
        body_style
    ))
    story.append(Spacer(1, 6))

    # Project 2
    story.append(Paragraph("<b>Enterprise Graph RAG Engine</b>", bold_body_style))
    story.append(Paragraph("<i>Tech: LangGraph, ChromaDB, PyTorch, FastAPI, Azure AI Foundry</i>", body_style))
    story.append(Paragraph(
        "• Architected a production multi-agent knowledge graph retrieval pipeline decreasing hallucination rates by 42% across 50,000 corporate documents.<br/>"
        "• Reduced semantic search latency by 35% through custom FAISS indexing and dynamic re-ranking.",
        body_style
    ))
    story.append(Spacer(1, 6))

    # Project 3
    story.append(Paragraph("<b>PydanticAI Financial Document Extractor</b>", bold_body_style))
    story.append(Paragraph("<i>Tech: PydanticAI, LiteLLM, Redis, FAISS, Docker</i>", body_style))
    story.append(Paragraph(
        "• Extracted multi-page balance sheets and quarterly filings with strict Pydantic type safety, processing 10,000+ pages/hr at 99.8% schema validation accuracy.<br/>"
        "• Integrated automated outlier detection and validation alarms via Slack/Telegram webhooks.",
        body_style
    ))
    story.append(Spacer(1, 8))

    # Experience
    story.append(Paragraph("WORK EXPERIENCE", section_head_style))
    story.append(Paragraph("<b>AI Engineer | Nexus AI Labs</b> (Bengaluru, India) — <i>Jul 2023 - Present</i>", bold_body_style))
    story.append(Paragraph(
        "• Engineered autonomous agents that automate complex research synthesis and enterprise compliance auditing, cutting client review time by 65%.<br/>"
        "• Deployed FastAPI microservices serving LLM inference with dynamic token streaming and Redis semantic caching.",
        body_style
    ))
    story.append(Spacer(1, 8))

    # Education
    story.append(Paragraph("EDUCATION", section_head_style))
    story.append(Paragraph("<b>B.Tech in Computer Science and Engineering</b> — National Institute of Technology (NIT) — <i>Graduated 2023 (CGPA: 8.8/10.0)</i>", body_style))

    doc.build(story)
    print(f"Generated resume at {output_path}")

if __name__ == "__main__":
    out1 = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "config", "sample_resume.pdf")
    out2 = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "config", "Resume.pdf")
    generate_sample_resume(out1)
    generate_sample_resume(out2)
