"""Validated discovery cadence and source configuration, shared by UI and scheduler."""
from __future__ import annotations

import json
import os
from pathlib import Path
from pydantic import BaseModel, Field, field_validator

ROOT = Path(__file__).resolve().parents[1]
SETTINGS_PATH = Path(os.getenv("AUTOAPPLY_DISCOVERY_SETTINGS", str(ROOT / "config/discovery_settings.json")))


class DiscoverySettings(BaseModel):
    enabled: bool = True
    telegram_alerts_enabled: bool = True
    work_window_seconds: int = Field(900, ge=60, le=3600)
    break_seconds: int = Field(300, ge=60, le=86400)
    telegram_interval_seconds: int = Field(60, ge=60, le=3600)
    ats_interval_seconds: int = Field(300, ge=180, le=86400)
    boards_interval_seconds: int = Field(900, ge=300, le=86400)
    search_interval_seconds: int = Field(1800, ge=600, le=86400)
    telegram_channels: list[str] = Field(default_factory=lambda: ["Jobs204", "ml_ds_ai_jobs"], max_length=30)
    job_boards: list[str] = Field(default_factory=lambda: ["linkedin", "indeed", "naukri", "glassdoor", "google"])
    boards_queries_per_cycle: int = Field(24, ge=1, le=60)
    source_batch_size: int = Field(30, ge=1, le=150)
    search_enabled: bool = True
    search_queries_per_cycle: int = Field(8, ge=1, le=24)
    search_recency: str = 'w'
    social_interval_seconds: int = Field(300, ge=60, le=86400)
    news_feeds: list[str] = Field(default_factory=list, max_length=30)
    youtube_channels: list[str] = Field(default_factory=list, max_length=30)
    instagram_accounts: list[str] = Field(default_factory=list, max_length=20)
    announcement_urls: list[str] = Field(default_factory=list, max_length=50)
    recheck_limit: int = Field(48, ge=1, le=200)
    hosting_publish_enabled: bool = True
    results_per_query: int = Field(12, ge=1, le=50)
    hours_old: int = Field(72, ge=1, le=720)
    concurrency: int = Field(3, ge=1, le=6)
    remote_feeds: bool = True
    workday_sites: list[dict[str, str]] = Field(default_factory=list, max_length=20)

    @field_validator('search_recency')
    @classmethod
    def recency(cls, value):
        if value not in {'d', 'w', 'm'}:
            raise ValueError('Search recency must be d (day), w (week), or m (month).')
        return value

    @field_validator('news_feeds', 'announcement_urls')
    @classmethod
    def feed_urls(cls, values):
        from modules.web_safety import public_job_url
        if any(not public_job_url(value) for value in values):
            raise ValueError('Feeds and announcements require public HTTP or HTTPS URLs.')
        return list(dict.fromkeys(values))

    @field_validator('youtube_channels')
    @classmethod
    def youtube_ids(cls, values):
        import re
        if any(not re.fullmatch(r'UC[A-Za-z0-9_-]{22}', value) for value in values):
            raise ValueError('Use YouTube channel IDs starting with UC; handles can be followed through web search.')
        return list(dict.fromkeys(values))

    @field_validator('instagram_accounts')
    @classmethod
    def instagram_ids(cls, values):
        if any(not value.isdigit() for value in values):
            raise ValueError('Use numeric Instagram account IDs for a connected account, or add public post URLs to announcements.')
        return list(dict.fromkeys(values))

    @field_validator("telegram_channels")
    @classmethod
    def channels(cls, values):
        import re
        result = []
        for value in values:
            value = value.strip().lstrip("@")
            if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{3,63}", value):
                raise ValueError("Enter public Telegram channel usernames, such as Jobs204.")
            if value.lower() not in [v.lower() for v in result]:
                result.append(value)
        return result

    @field_validator("job_boards")
    @classmethod
    def boards(cls, values):
        if any(v not in {"linkedin", "naukri", "indeed", "glassdoor", "google"} for v in values):
            raise ValueError("Unsupported job board.")
        return list(dict.fromkeys(values))

    @field_validator("workday_sites")
    @classmethod
    def workday(cls, values):
        from urllib.parse import urlsplit
        for site in values:
            parts = urlsplit(site.get("url", ""))
            if (parts.scheme != "https" or not (parts.hostname or "").endswith(".myworkdayjobs.com")
                    or not parts.path.strip("/") or parts.username or parts.password or parts.query):
                raise ValueError("Workday sites must be HTTPS employer board URLs on myworkdayjobs.com.")
        return values


def load_discovery_settings() -> DiscoverySettings:
    if SETTINGS_PATH.is_file():
        return DiscoverySettings.model_validate_json(SETTINGS_PATH.read_text(encoding="utf-8-sig"))
    return DiscoverySettings()


def save_discovery_settings(patch: dict) -> DiscoverySettings:
    settings = DiscoverySettings.model_validate({**load_discovery_settings().model_dump(), **patch})
    temporary = SETTINGS_PATH.with_suffix(".json.tmp")
    SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
    temporary.write_text(json.dumps(settings.model_dump(), indent=2) + "\n", encoding="utf-8")
    temporary.replace(SETTINGS_PATH)
    return settings
