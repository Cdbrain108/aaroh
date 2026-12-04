"""
Deterministic Visa Sponsorship and Remote Scope Detector
========================================================
Detects visa sponsorship eligibility and remote geographic availability.
Invariants:
- Negative authorization phrases (e.g. 'no visa sponsorship', 'US citizens only') strictly defeat positive ones.
- 'remote (US only)' is classified as 'remote_region_locked' and excluded from candidate eligibility.
- 'UNKNOWN' is preserved and NEVER inflated to 'YES'.
- Stores verbatim quotes as verifiable evidence.
"""
from __future__ import annotations
import re
from typing import Dict, Any, Tuple, Optional
from pydantic import BaseModel, Field

class VisaRemoteAssessment(BaseModel):
    visa_sponsorship: str = "UNKNOWN"          # YES, NO, UNKNOWN
    visa_evidence: Optional[str] = None
    relocation_support: str = "UNKNOWN"        # YES, NO, UNKNOWN
    relocation_evidence: Optional[str] = None
    remote_type: str = "unknown"               # onsite, hybrid, remote_worldwide, remote_region_locked, unknown
    remote_scope_text: Optional[str] = None
    work_auth_required: Optional[str] = None
    is_accessible_to_candidate: bool = False   # True if eligible worldwide remote OR sponsored

# Positive Visa Indicators
POSITIVE_VISA_PATTERNS = [
    (r"\b(visa sponsorship\s+(?:is\s+)?available)\b", "visa sponsorship available"),
    (r"\b(we\s+(?:can\s+)?sponsor\s+(?:visas?|work\s+permits?))\b", "we sponsor visas"),
    (r"\b(visa\s+sponsorship\s+provided)\b", "visa sponsorship provided"),
    (r"\b(h-?1b\s+sponsorship\s+available)\b", "H-1B sponsorship available"),
    (r"\b(willing\s+to\s+sponsor\s+(?:the\s+right\s+candidate|visas?))\b", "willing to sponsor visas"),
    (r"\b(skilled\s+worker\s+visa\s+sponsorship)\b", "Skilled Worker visa sponsorship"),
    (r"\b(eu\s+blue\s+card\s+sponsorship)\b", "EU Blue Card sponsorship"),
    (r"\b(open\s+to\s+international\s+(?:applicants|candidates))\b", "open to international candidates"),
]

# Negative Visa Indicators
NEGATIVE_VISA_PATTERNS = [
    (r"\b(no\s+visa\s+sponsorship\s+(?:is\s+)?available)\b", "no visa sponsorship available"),
    (r"\b(unable\s+to\s+sponsor\s+(?:visas?|work\s+permits?|employment))\b", "unable to sponsor visas"),
    (r"\b(without\s+(?:the\s+need\s+for\s+)?(?:visa\s+)?sponsorship)\b", "without sponsorship"),
    (r"\b(must\s+be\s+(?:legally\s+)?authorized\s+to\s+work\s+in\s+[^.\n;]+without\s+sponsorship)\b", "authorized without sponsorship"),
    (r"\b(us\s+citizens?\s+(?:or\s+permanent\s+residents?|green\s+card\s+holders?)\s+only)\b", "US citizens only"),
    (r"\b(not\s+offering\s+sponsorship)\b", "not offering sponsorship"),
    (r"\b(security\s+clearance\s+required)\b", "security clearance required"),
]

# Positive Relocation Indicators
POSITIVE_RELOCATION_PATTERNS = [
    (r"\b(relocation\s+(?:assistance|package|support|allowance)\s+(?:provided|available|offered))\b", "relocation assistance offered"),
    (r"\b(will\s+assist\s+with\s+relocation)\b", "assist with relocation"),
    (r"\b(relocation\s+covered)\b", "relocation covered"),
]

NEGATIVE_RELOCATION_PATTERNS = [
    (r"\b(no\s+relocation\s+(?:assistance|package|allowance))\b", "no relocation assistance"),
    (r"\b(local\s+candidates\s+only)\b", "local candidates only"),
]

# Remote Scope Patterns
WORLDWIDE_REMOTE_PATTERNS = [
    (r"\b(work\s+from\s+anywhere(?:\s+in\s+the\s+world)?)\b", "work from anywhere"),
    (r"\b(remote\s*[-–—]\s*(?:worldwide|global|anywhere|apac|india))\b", "remote worldwide/APAC/India"),
    (r"\b(100%\s+remote\s+(?:globally|worldwide|anywhere))\b", "100% remote worldwide"),
    (r"\b(hire\s+(?:anywhere|globally|worldwide))\b", "hire anywhere globally"),
    (r"\b(open\s+to\s+candidates\s+in\s+india)\b", "open to candidates in India"),
]

REGION_LOCKED_REMOTE_PATTERNS = [
    (r"\b(remote\s*\(\s*(?:us|usa|united states|uk|canada|eu|europe)\s+only\s*\))\b", "remote region locked"),
    (r"\b(must\s+reside\s+in\s+(?:the\s+)?(?:us|usa|united states|uk|canada|germany))\b", "must reside in specific country"),
    (r"\b(us\s+based\s+candidates?\s+only)\b", "US based candidates only"),
    (r"\b(only\s+open\s+to\s+residents\s+of\s+[^.\n;]+)\b", "only open to residents of region"),
]

def analyze_visa_and_remote(title: str, text: str, location: Optional[str] = None) -> VisaRemoteAssessment:
    full_corpus = f"{title or ''}\n{location or ''}\n{text or ''}".lower()

    # 1. Evaluate Visa Sponsorship
    visa_status = "UNKNOWN"
    visa_quote = None

    # Check negative visa first
    for pat, label in NEGATIVE_VISA_PATTERNS:
        m = re.search(pat, full_corpus)
        if m:
            visa_status = "NO"
            visa_quote = m.group(0).strip()
            break

    # If not explicitly negative, check positive
    if visa_status != "NO":
        for pat, label in POSITIVE_VISA_PATTERNS:
            m = re.search(pat, full_corpus)
            if m:
                visa_status = "YES"
                visa_quote = m.group(0).strip()
                break

    # 2. Evaluate Relocation
    reloc_status = "UNKNOWN"
    reloc_quote = None
    for pat, label in NEGATIVE_RELOCATION_PATTERNS:
        m = re.search(pat, full_corpus)
        if m:
            reloc_status = "NO"
            reloc_quote = m.group(0).strip()
            break

    if reloc_status != "NO":
        for pat, label in POSITIVE_RELOCATION_PATTERNS:
            m = re.search(pat, full_corpus)
            if m:
                reloc_status = "YES"
                reloc_quote = m.group(0).strip()
                break

    # 3. Evaluate Remote Scope
    remote_type = "unknown"
    remote_scope_text = None

    # Check region-locked remote first
    for pat, label in REGION_LOCKED_REMOTE_PATTERNS:
        m = re.search(pat, full_corpus)
        if m:
            remote_type = "remote_region_locked"
            remote_scope_text = m.group(0).strip()
            break

    # Check worldwide / India remote
    if remote_type != "remote_region_locked":
        for pat, label in WORLDWIDE_REMOTE_PATTERNS:
            m = re.search(pat, full_corpus)
            if m:
                remote_type = "remote_worldwide"
                remote_scope_text = m.group(0).strip()
                break

    # General fallback based on location / text indicators
    if remote_type == "unknown":
        if re.search(r"\b(remote|work from home|telecommute)\b", full_corpus):
            loc_lower = (location or "").lower()
            if any(c in loc_lower for c in ["united states", "usa", "us ", "california", "new york", "london", "uk only"]):
                remote_type = "remote_region_locked"
                remote_scope_text = f"Remote restricted to location: {location}"
            elif any(c in loc_lower for c in ["india", "bengaluru", "hyderabad", "delhi", "pune", "apac", "worldwide", "anywhere"]):
                remote_type = "remote_worldwide"
                remote_scope_text = f"Remote open to candidate location: {location}"
            else:
                remote_type = "remote_region_locked"
                remote_scope_text = f"Region unspecified remote: {location}"
        elif re.search(r"\b(hybrid)\b", full_corpus):
            remote_type = "hybrid"
        elif re.search(r"\b(on-?site|in-?office)\b", full_corpus) or (location and any(c in location.lower() for c in ["usa", "new york", "london", "uk", "germany", "india"])):
            remote_type = "onsite"

    # Candidate accessibility:
    # 1. Worldwide remote is accessible from India
    # 2. Onsite/relocation abroad is accessible ONLY if visa_sponsorship == 'YES'
    # Relocation without visa sponsorship cannot sponsor foreign candidate
    if remote_type == "remote_worldwide":
        accessible = True
    elif visa_status == "YES":
        accessible = True
    else:
        accessible = False

    return VisaRemoteAssessment(
        visa_sponsorship=visa_status,
        visa_evidence=visa_quote,
        relocation_support=reloc_status,
        relocation_evidence=reloc_quote,
        remote_type=remote_type,
        remote_scope_text=remote_scope_text,
        is_accessible_to_candidate=accessible
    )
