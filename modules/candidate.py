"""The saved candidate profile is the sole source of application answers."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
PROFILE_PATH = Path(os.getenv("AUTOAPPLY_PROFILE_PATH", str(ROOT / "config/candidate_profile.json")))


def load_candidate_profile() -> dict[str, Any]:
    with PROFILE_PATH.open(encoding="utf-8-sig") as stream:
        profile = json.load(stream)
    if not isinstance(profile, dict):
        raise ValueError("The candidate profile must be a JSON object.")
    return profile


def profile_hash(profile: dict) -> str:
    return hashlib.sha256(json.dumps(profile, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def merge_profile(patch: dict) -> dict:
    """A partial UI update must not erase education, links, answers or projects."""
    if not isinstance(patch, dict):
        raise ValueError("Expected a profile object.")
    current = load_candidate_profile()

    def merge(base, update):
        for key, value in update.items():
            if isinstance(value, dict) and isinstance(base.get(key), dict):
                merge(base[key], value)
            else:
                base[key] = value

    merge(current, patch)
    years = current.get("career_preferences", {}).get("years_of_experience", 0)
    if not isinstance(years, (int, float)) or isinstance(years, bool) or not 0 <= years <= 60:
        raise ValueError("Years of experience must be a number between 0 and 60.")
    if not isinstance(current.get("core_skills", []), list):
        raise ValueError("Skills must be a list.")
    temporary = PROFILE_PATH.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(current, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(PROFILE_PATH)
    return current


def resume_metadata(path: str | None = None, profile: dict | None = None) -> dict:
    profile = profile if profile is not None else load_candidate_profile()
    selected = path or profile.get("documents", {}).get("resume_path") or "config/Resume.pdf"
    resume = Path(selected)
    if not resume.is_absolute():
        resume = ROOT / resume
    resume = resume.resolve()
    # An explicit missing/invalid file must never silently select another resume.
    if not resume.is_file():
        raise ValueError("The selected resume does not exist. Upload a PDF in My Profile.")
    data = resume.read_bytes()
    if len(data) < 10240:
        raise ValueError("Selected resume is too small to be the verified candidate PDF.")
    if resume.suffix.lower() != ".pdf" or not data.startswith(b"%PDF-"):
        raise ValueError("The selected resume must be a PDF.")
    from pypdf import PdfReader
    try:
        reader = PdfReader(str(resume))
        if reader.is_encrypted or not reader.pages:
            raise ValueError("The PDF is encrypted or empty.")
    except Exception as exc:
        raise ValueError("The resume PDF could not be read.") from exc
    return {"path": str(resume), "filename": resume.name, "bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest()}
