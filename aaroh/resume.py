"""Resume text extraction (PDF, DOCX, TXT, MD) and evidence snippet mining."""
from __future__ import annotations

import functools
import io
import re
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

from pypdf import PdfReader

RESUME_FILE_LIMIT = 5_000_000
MAX_DOCX_XML_BYTES = 10_000_000
MAX_RESUME_CHARS = 100_000

KNOWN_SKILLS_CATALOG: tuple[str, ...] = (
    "Python", "FastAPI", "Django", "Flask", "LangGraph", "LangChain", "MCP", "FastMCP",
    "PyTorch", "TensorFlow", "Scikit-Learn", "Transformers", "Hugging Face", "RAG",
    "Vector Databases", "Qdrant", "Pinecone", "ChromaDB", "Milvus", "FAISS",
    "LoRA", "QLoRA", "Fine-Tuning", "Prompt Engineering", "CrewAI", "AutoGen",
    "OpenAI", "Anthropic", "Groq", "SQL", "PostgreSQL", "MySQL", "SQLite", "MongoDB",
    "Redis", "Docker", "Kubernetes", "AWS", "GCP", "Azure", "Git", "Linux", "REST",
    "GraphQL", "JavaScript", "TypeScript", "React", "Node.js", "Go", "Rust", "C++", "Java",
    "OpenCV", "NLP", "Computer Vision", "MLflow", "Ragas", "LangSmith", "Celery",
)

SKILL_SYNONYMS: dict[str, tuple[str, ...]] = {
    "MCP": ("mcp", "model context protocol", "fastmcp"),
    "RAG": ("rag", "retrieval augmented generation", "retrieval-augmented generation"),
    "Generative AI": ("generative ai", "genai", "gen ai"),
    "Agentic AI": ("agentic ai", "agentic", "multi-agent", "ai agents"),
    "Machine Learning": ("machine learning", "ml"),
    "LLM": ("llm", "llms", "large language model", "large language models"),
    "PyTorch": ("pytorch", "torch"),
    "Scikit-Learn": ("scikit-learn", "sklearn"),
    "PostgreSQL": ("postgresql", "postgres"),
    "Vector Databases": ("vector database", "vector databases", "vector store", "embeddings"),
    "Fine-Tuning": ("fine-tuning", "fine tuning", "finetuning", "peft"),
}


def extract_docx_text(raw: bytes) -> str:
    """Extract paragraph text from a .docx ZIP XML safely with size limits."""
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        total_uncompressed = sum(info.file_size for info in zf.infolist())
        if total_uncompressed > MAX_DOCX_XML_BYTES:
            raise ValueError("DOCX archive uncompressed content is too large.")
        xml_names = [n for n in zf.namelist() if n in {"word/document.xml", "word/header1.xml", "word/footer1.xml"}]
        if "word/document.xml" not in xml_names:
            raise ValueError("Invalid DOCX structure: missing word/document.xml.")
        chunks: list[str] = []
        for name in xml_names:
            data = zf.read(name)
            root = ET.fromstring(data)
            for elem in root.iter():
                tag = elem.tag.split("}")[-1]
                if tag in {"p", "tr"}:
                    chunks.append("\n")
                elif tag == "tab":
                    chunks.append(" ")
                elif tag == "t" and elem.text:
                    chunks.append(elem.text)
        return "".join(chunks)


def extract_pdf_text(raw: bytes) -> str:
    """Extract selectable text from an unencrypted PDF file."""
    reader = PdfReader(io.BytesIO(raw))
    if reader.is_encrypted:
        raise ValueError("Encrypted PDFs cannot be parsed. Upload an unencrypted PDF or paste text.")
    if not reader.pages:
        raise ValueError("The PDF has no readable pages.")
    pages = [(page.extract_text() or "") for page in reader.pages]
    return "\n".join(pages)


def extract_resume_text(filename: str, raw: bytes) -> str:
    """Validate and extract plain text from PDF, DOCX, TXT, or Markdown uploads."""
    ext = Path(filename or "").suffix.lower()
    if ext not in {".pdf", ".docx", ".txt", ".md"}:
        raise ValueError("Upload a PDF, DOCX, TXT, or Markdown file.")
    if len(raw) > RESUME_FILE_LIMIT:
        raise ValueError("Choose a résumé file under 5 MB.")
    try:
        if ext == ".pdf":
            text = extract_pdf_text(raw)
        elif ext == ".docx":
            text = extract_docx_text(raw)
        else:
            text = raw.decode("utf-8")
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("The résumé could not be read. Try exporting it as text or paste directly.") from exc

    cleaned = text.replace("\x00", "").strip()
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    if not cleaned:
        raise ValueError("No readable text was found. For a scanned PDF, copy or OCR its text first.")
    if len(cleaned) > MAX_RESUME_CHARS:
        raise ValueError("Use a résumé under 100,000 text characters.")
    return cleaned


def skill_in_text(skill: str, text: str) -> bool:
    """Check whether *skill* or one of its known aliases appears cleanly in *text*."""
    haystack = (text or "").lower()
    candidates = SKILL_SYNONYMS.get(skill, (skill,))
    for term in candidates:
        pattern = r"(?<![\w+#])" + re.escape(term.lower()) + r"(?![\w+#])"
        if re.search(pattern, haystack):
            return True
    return False


@functools.lru_cache(maxsize=16)
def _extract_skills_tuple(resume_text: str) -> tuple[str, ...]:
    if not resume_text:
        return ()
    found: list[str] = []
    for skill in KNOWN_SKILLS_CATALOG:
        if skill_in_text(skill, resume_text):
            found.append(skill)
    for canonical, aliases in SKILL_SYNONYMS.items():
        if canonical not in found and any(skill_in_text(alias, resume_text) for alias in aliases):
            found.append(canonical)
    return tuple(found)


def extract_skills_from_resume(resume_text: str) -> list[str]:
    """Identify catalog skills actually evidenced in the résumé text."""
    return list(_extract_skills_tuple(resume_text or ""))


def find_resume_evidence(resume_text: str, skills: list[str], limit: int = 5) -> list[str]:
    """Return exact résumé lines/sentences supporting the matched skills."""
    if not resume_text or not skills:
        return []
    segments = [
        seg.strip()
        for seg in re.split(r"\r?\n|(?<=[.!?])\s+", resume_text)
        if seg.strip()
    ]
    hits: list[str] = []
    for seg in segments:
        if any(skill_in_text(skill, seg) for skill in skills):
            snippet = seg[:250]
            if snippet not in hits:
                hits.append(snippet)
            if len(hits) >= limit:
                break
    return hits


def build_profile_draft_from_resume(resume_text: str) -> dict:
    """Create a reviewable profile draft from uploaded/pasted résumé text."""
    skills = extract_skills_from_resume(resume_text)
    role_hints: list[str] = []
    lower = resume_text.lower()
    role_candidates = [
        ("AI Engineer", ("ai engineer", "artificial intelligence", "genai", "generative ai")),
        ("ML Engineer", ("machine learning", "ml engineer", "pytorch", "scikit-learn")),
        ("Agentic AI Developer", ("agentic", "langgraph", "mcp", "multi-agent")),
        ("Backend Engineer", ("fastapi", "django", "backend", "postgresql")),
    ]
    for title, cues in role_candidates:
        if any(cue in lower for cue in cues):
            role_hints.append(title)
    if not role_hints:
        role_hints = ["AI Engineer", "ML Engineer"]

    return {
        "resume_text": resume_text,
        "extracted_skills": skills,
        "suggested_roles": role_hints[:4],
        "cited_snippets": find_resume_evidence(resume_text, skills, limit=6),
    }
