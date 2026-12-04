"""Typed domain contracts for Aaroh Job Research MCP."""
from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator


def utc_now_iso() -> str:
    """Return an ISO-8601 UTC timestamp with trailing Z."""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


class WorkplaceMode(str, Enum):
    ANY = "any"
    REMOTE = "remote"
    HYBRID = "hybrid"
    ONSITE = "onsite"
    UNKNOWN = "unknown"


class TrackerStatus(str, Enum):
    NEW = "new"
    SHORTLISTED = "shortlisted"
    APPLIED = "applied"
    SKIPPED = "skipped"


class EligibilityBucket(str, Enum):
    ELIGIBLE = "eligible"
    REVIEW_NEEDED = "review_needed"
    INELIGIBLE = "ineligible"


class ListingVerificationStatus(str, Enum):
    VERIFIED_OPEN = "verified_open"
    CLOSED = "closed"
    STALE_PARTIAL = "stale_partial"
    UNVERIFIED_LEAD = "unverified_lead"


class ApplyUrlVerificationStatus(str, Enum):
    VERIFIED_OFFICIAL = "verified_official"
    PORTAL_IMPORT = "portal_import"
    BLOCKED_OR_INVALID = "blocked_or_invalid"
    UNVERIFIED = "unverified"


class RunMode(str, Enum):
    FIXTURE = "fixture"
    LIVE = "live"
    ATS_ONLY = "ats_only"


class ProfileInput(BaseModel):
    """Candidate search profile and preferences owned by the Aaroh website."""

    resume_text: str = Field(default="", max_length=100_000)
    roles: list[str] = Field(default_factory=list, max_length=20)
    skills: list[str] = Field(default_factory=list, max_length=40)
    locations: list[str] = Field(default_factory=lambda: ["Bengaluru"])
    workplace: Literal["any", "remote", "hybrid", "onsite"] = "any"
    min_experience_years: float = Field(default=0.0, ge=0.0, le=30.0)
    max_experience_years: float = Field(default=1.0, ge=0.0, le=30.0)
    lookback_days: int = Field(default=7, ge=1, le=90)
    priority_hours: int = Field(default=72, ge=1, le=720)
    minimum_pay: float | None = Field(default=None, ge=0.0)
    currency: str = Field(default="INR", max_length=3)
    boards: list[str] = Field(default_factory=list, max_length=50)
    seed_domains: list[str] = Field(default_factory=list, max_length=50)
    portfolio_projects: list[dict[str, str]] = Field(default_factory=list, max_length=20)
    cloud_resume_explanation_opt_in: bool = False

    @field_validator("currency")
    @classmethod
    def _upper_currency(cls, value: str) -> str:
        cleaned = (value or "").strip().upper()
        if cleaned and (len(cleaned) != 3 or not cleaned.isalpha()):
            raise ValueError("Currency must be a 3-letter ISO code like INR or USD.")
        return cleaned or "INR"


class RunRequest(BaseModel):
    """Start a discovery, verification, and ranking workflow run."""

    mode: RunMode = RunMode.FIXTURE
    cities: list[str] = Field(default_factory=lambda: ["Bengaluru"])
    roles: list[str] = Field(default_factory=list)
    lookback_days: int = Field(default=7, ge=1, le=90)
    priority_hours: int = Field(default=72, ge=1, le=720)
    include_india_remote: bool = True
    enable_firecrawl_fallback: bool = False
    enable_hunter_enrichment: bool = False
    idempotency_key: str | None = Field(default=None, max_length=128)


class RunSpec(BaseModel):
    """Frozen execution specification produced by the Scope stage."""

    run_id: str
    mode: RunMode
    cities: list[str]
    city_aliases: list[str]
    role_families: list[str]
    lookback_days: int
    priority_hours: int
    include_india_remote: bool
    profile_version: str
    policy_version: str
    matcher_version: str
    max_queries: int = 10
    max_crawl_pages: int = 25
    enable_firecrawl_fallback: bool = False
    enable_hunter_enrichment: bool = False
    started_at: str


class CompanyLead(BaseModel):
    """Discovered or seeded startup/employer lead."""

    company_id: str
    name: str
    domain: str
    domain_aliases: list[str] = Field(default_factory=list)
    careers_url: str = ""
    city_tags: list[str] = Field(default_factory=list)
    origin: str = "seed"
    source_url: str = ""
    board_keys: list[str] = Field(default_factory=list)
    verified_at: str | None = None
    status: str = "lead"


class EvidenceQuote(BaseModel):
    """Verbatim source line + offset backing a normalized claim."""

    field: str
    statement: str
    source_url: str
    source_type: str
    observed_at: str
    offset_start: int | None = None
    offset_end: int | None = None


class JobObservation(BaseModel):
    """Single source observation for a posting during a run."""

    observation_id: str
    job_id: str
    run_id: str
    source_id: str
    source_type: str
    source_url: str
    official_apply_url: str
    checked_at: str
    snapshot_completeness: Literal["complete", "partial", "lead_only"] = "complete"
    posted_at: str | None = None
    posted_at_precision: str = "unknown"
    quotes: list[EvidenceQuote] = Field(default_factory=list)


class NormalizedPosting(BaseModel):
    """Typed posting normalized from ATS, JSON-LD, Firecrawl, or portal import."""

    job_id: str
    source_id: str
    company_id: str
    company: str
    company_domain: str = ""
    title: str
    location: str = ""
    work_mode: Literal["remote", "hybrid", "onsite", "unknown"] = "unknown"
    remote_scope: str = "unknown"
    description: str = ""
    official_apply_url: str
    source_url: str = ""
    requisition_id: str = ""
    posted_at: str | None = None
    posted_at_precision: Literal["exact", "day", "relative", "unknown"] = "unknown"
    pay_min: float | None = None
    pay_max: float | None = None
    pay_currency: str | None = None
    pay_period: str | None = None
    experience_min_years: float | None = None
    experience_max_years: float | None = None
    experience_raw: str = ""
    listing_verification: ListingVerificationStatus = ListingVerificationStatus.VERIFIED_OPEN
    apply_url_verification: ApplyUrlVerificationStatus = ApplyUrlVerificationStatus.VERIFIED_OFFICIAL
    snapshot_completeness: Literal["complete", "partial", "lead_only"] = "complete"
    imported: bool = False
    is_synthetic: bool = False
    quotes: list[EvidenceQuote] = Field(default_factory=list)


class MatchBreakdown(BaseModel):
    """Deterministic component breakdown + unknowns + evidence pairs."""

    eligibility: EligibilityBucket
    eligibility_reasons: list[str] = Field(default_factory=list)
    score: int = Field(ge=0, le=100)
    similarity_score: float = Field(default=0.0, ge=0.0, le=100.0)
    fresher_fit: Literal["fresher_match", "undisclosed", "experienced_only"] = "undisclosed"
    jd_experience_evidence: str = ""
    jd_highlights: list[str] = Field(default_factory=list)
    known_evidence_coverage: float = Field(ge=0.0, le=1.0)
    required_skill_points: float = 0.0
    role_points: float = 0.0
    experience_points: float = 0.0
    location_work_points: float = 0.0
    preferred_skill_points: float = 0.0
    matched_skills: list[str] = Field(default_factory=list)
    resume_backed_skills: list[str] = Field(default_factory=list)
    missing_skills: list[str] = Field(default_factory=list)
    matching_projects: list[str] = Field(default_factory=list)
    tailored_pitch: str = ""
    unknowns: list[str] = Field(default_factory=list)
    resume_evidence: list[str] = Field(default_factory=list)
    posting_evidence: list[EvidenceQuote] = Field(default_factory=list)
    recency_bucket: Literal["priority_72h", "within_7d", "older", "unknown"] = "unknown"
    location_verdict: str = "unknown"
    work_mode_verdict: str = "unknown"
    pay_verdict: str = "unknown"
    explanation: str = ""
    explanation_route: str = "local_evidence_templates"


class ContactChannel(BaseModel):
    """Hiring channel with explicit provenance tier."""

    contact_id: str
    company_id: str
    job_id: str | None = None
    channel_type: str
    channel_value: str
    provenance: Literal["employer_published", "vendor_found", "unknown"]
    source_url: str
    checked_at: str
    expires_at: str | None = None
    status: str = "verified"


class PortalJobImportItem(BaseModel):
    """Candidate-supplied portal job imported without scraping the portal."""

    url: str = Field(min_length=8, max_length=2048)
    title: str = Field(min_length=1, max_length=250)
    company: str = Field(default="", max_length=150)
    location: str = Field(default="", max_length=300)
    description: str = Field(default="", max_length=4500)
    workplace: Literal["unknown", "remote", "hybrid", "onsite"] = "unknown"
    posted_at: str | None = None


class StatusPatch(BaseModel):
    """Manual application tracker update."""

    status: TrackerStatus
    note: str = Field(default="", max_length=2000)
    recorded_by: str = Field(default="Candidate", max_length=80)
