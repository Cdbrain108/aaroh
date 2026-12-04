"""Bengaluru/India seed catalog and scope/board discovery helpers."""
from __future__ import annotations

import re
from typing import Any

from aaroh.ats_adapters import parse_board
from aaroh.models import ProfileInput

BENGALURU_DEFAULT_SEEDS: list[dict[str, Any]] = [
    {"name": "Gushwork", "domain": "gushwork.ai", "careers_url": "https://www.gushwork.ai/careers", "board": "lever:gushwork", "cities": ["Bengaluru"]},
    {"name": "Drivetrain", "domain": "drivetrain.ai", "careers_url": "https://www.drivetrain.ai/careers", "board": "lever:drivetrain", "cities": ["Bengaluru"]},
    {"name": "Sarvam AI", "domain": "sarvam.ai", "careers_url": "https://www.sarvam.ai/careers", "board": "ashby:sarvam", "cities": ["Bengaluru"]},
    {"name": "Smallest AI", "domain": "smallest.ai", "careers_url": "https://smallest.ai/careers", "board": "ashby:smallest", "cities": ["Bengaluru"]},
    {"name": "Level AI", "domain": "thelevel.ai", "careers_url": "https://thelevel.ai/careers", "board": "ashby:Level-AI", "cities": ["Bengaluru"]},
]

BOARD_URL_PATTERN = re.compile(
    r"https://(?:boards\.greenhouse\.io|job-boards\.greenhouse\.io|jobs\.lever\.co|jobs\.eu\.lever\.co|jobs\.ashbyhq\.com)/[a-z0-9][a-z0-9_-]*",
    re.I,
)


def normalize_city_aliases(cities: list[str]) -> tuple[list[str], list[str]]:
    clean = [c.strip() for c in cities if c and c.strip()] or ["Bengaluru"]
    aliases: list[str] = []
    for c in clean:
        if c.lower() in {"bengaluru", "bangalore"}:
            aliases.extend(["Bengaluru", "Bangalore"])
        else:
            aliases.append(c)
    return clean, list(dict.fromkeys(aliases))


def is_valid_scope(cities: list[str], profile: ProfileInput) -> bool:
    if not cities:
        return False
    return bool(profile.resume_text.strip() or profile.roles or profile.skills)


def discover_boards_in_text(text: str) -> list[str]:
    found: list[str] = []
    for match in BOARD_URL_PATTERN.findall(text or ""):
        try:
            board = parse_board(match)
            if board["key"] not in found:
                found.append(board["key"])
        except ValueError:
            pass
    return found
