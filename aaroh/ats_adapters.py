"""Official ATS adapters (Greenhouse, Lever, Ashby) and structured HTML/JSON-LD parser."""
from __future__ import annotations

import html
import json
import re
from datetime import datetime, timezone
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpx

from aaroh.fixtures import (
    synthetic_ashby_feeds,
    synthetic_greenhouse_feeds,
    synthetic_lever_feeds,
)
from aaroh.models import (
    ApplyUrlVerificationStatus,
    ContactChannel,
    EvidenceQuote,
    ListingVerificationStatus,
    NormalizedPosting,
    utc_now_iso,
)
from aaroh.safety import extract_registrable_domain, is_public_http_url, safe_public_get, stable_hash

ATS_PROVIDERS = {
    "greenhouse": {
        "api": "https://boards-api.greenhouse.io/v1/boards/",
        "apply_host": "job-boards.greenhouse.io",
        "allowed_hosts": {"boards-api.greenhouse.io", "boards.greenhouse.io", "job-boards.greenhouse.io"},
    },
    "lever": {
        "api": "https://api.lever.co/v0/postings/",
        "apply_host": "jobs.lever.co",
        "allowed_hosts": {"api.lever.co", "jobs.lever.co"},
    },
    "lever-eu": {
        "api": "https://api.eu.lever.co/v0/postings/",
        "apply_host": "jobs.eu.lever.co",
        "allowed_hosts": {"api.eu.lever.co", "jobs.eu.lever.co"},
    },
    "ashby": {
        "api": "https://api.ashbyhq.com/posting-api/job-board/",
        "apply_host": "jobs.ashbyhq.com",
        "allowed_hosts": {"api.ashbyhq.com", "jobs.ashbyhq.com"},
    },
}

BOARD_HOST_TO_PROVIDER = {
    "boards.greenhouse.io": "greenhouse",
    "job-boards.greenhouse.io": "greenhouse",
    "jobs.lever.co": "lever",
    "jobs.eu.lever.co": "lever-eu",
    "jobs.ashbyhq.com": "ashby",
}

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,79}$", re.I)
POSTING_ID_RE = re.compile(r"^[\w-]{1,120}$")
MAX_ATS_BYTES = 20_000_000


def parse_board(board_input: str) -> dict[str, str]:
    """Validate and normalize a Greenhouse, Lever, Lever-EU, or Ashby board identifier."""
    raw = (board_input or "").strip()
    shorthand = re.fullmatch(r"(greenhouse|lever(?:-eu)?|ashby):([a-z0-9][a-z0-9_-]{0,79})", raw, re.I)
    provider = ""
    slug = ""
    if shorthand:
        provider = shorthand.group(1).lower()
        slug = shorthand.group(2)
    else:
        try:
            parts = urlsplit(raw)
        except ValueError as exc:
            raise ValueError("Invalid board URL.") from exc
        host = (parts.hostname or "").lower()
        if (
            parts.scheme.lower() == "https"
            and not parts.port
            and not parts.username
            and not parts.password
            and host in BOARD_HOST_TO_PROVIDER
        ):
            provider = BOARD_HOST_TO_PROVIDER[host]
            segments = [s for s in parts.path.split("/") if s]
            slug = segments[0] if segments else ""

    if not provider or not SLUG_RE.match(slug):
        raise ValueError("Use a public Greenhouse, Lever, Lever EU, or Ashby board URL or provider:slug.")
    norm_slug = slug.lower() if provider != "ashby" else slug
    return {"provider": provider, "slug": norm_slug, "key": f"{provider}:{norm_slug}"}


def strip_html(raw: str) -> str:
    """Convert ATS HTML content to readable normalized plain text."""
    if not isinstance(raw, str):
        return ""
    text = html.unescape(raw)
    text = re.sub(r"<(script|style)\b[^>]*>[\s\S]*?</\1\s*>", " ", text, flags=re.I)
    text = re.sub(r"<br\s*/?>|</(?:p|div|li|h[1-6]|tr)>", "\n", text, flags=re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def normalize_work_mode(declared: str | None, location: str) -> str:
    val = (declared or "").strip().lower().replace("-", "").replace(" ", "")
    if val in {"remote", "hybrid", "onsite"}:
        return val
    if re.search(r"\bhybrid\b", location, re.I):
        return "hybrid"
    if re.search(r"\bon[\s-]?site\b", location, re.I):
        return "onsite"
    if re.search(r"\bremote\b", location, re.I):
        return "remote"
    return "unknown"


def normalize_pay(raw: dict[str, Any] | None) -> tuple[float | None, float | None, str | None, str | None]:
    if not isinstance(raw, dict):
        return None, None, None, None
    currency = raw.get("currency")
    pmin = raw.get("min")
    pmax = raw.get("max")
    interval = (raw.get("interval") or "").strip().lower()
    interval = re.sub(r"^per[-\s]+", "", interval)
    if (
        not isinstance(currency, str)
        or not re.fullmatch(r"[A-Za-z]{3}", currency.strip())
        or not isinstance(pmin, (int, float))
        or not isinstance(pmax, (int, float))
        or isinstance(pmin, bool)
        or isinstance(pmax, bool)
        or pmin < 0
        or pmin > pmax
    ):
        return None, None, None, None
    return float(pmin), float(pmax), currency.strip().upper(), interval or None


def _iso_from_any(value: Any) -> tuple[str | None, str]:
    if value is None:
        return None, "unknown"
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        secs = value / 1000.0 if value > 10_000_000_000 else float(value)
        dt = datetime.fromtimestamp(secs, tz=timezone.utc)
        return dt.replace(microsecond=0).isoformat().replace("+00:00", "Z"), "exact"
    raw = str(value).strip()
    if not raw:
        return None, "unknown"
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        precision = "day" if len(raw) <= 10 else "exact"
        return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"), precision
    except ValueError:
        return None, "unknown"


_EXP_IGNORE_LINE_RE = re.compile(
    r"\b(?:founded|established|ago|bachelor(?:'s)?|master(?:'s)?|degree|b\.tech|undergraduate|high\s+school|years\s+in\s+business)\b",
    re.I,
)
_EXP_CONTEXT_RE = re.compile(r"\b(?:experience|exp\.?|yoe|minimum|min\.?|at\s+least|required|prefer(?:red)?|fresher|entry[- ]level|intern)\b", re.I)


def extract_experience_bounds(text: str) -> tuple[float | None, float | None, str]:
    """Deep-scan posting text for mandatory experience bounds while ignoring degree/company-age noise."""
    candidates: list[tuple[int, float, float | None, str]] = []
    for line in re.split(r"\r?\n|(?<=[.!?])\s+", text or ""):
        clean = line.strip()
        if not clean:
            continue
        has_context = bool(_EXP_CONTEXT_RE.search(clean))
        if _EXP_IGNORE_LINE_RE.search(clean) and not has_context:
            continue
        if re.search(r"\b(fresher|fresh graduates?|no prior experience|entry[- ]level|0[- ]1\s*(?:years?|yrs?))\b", clean, re.I):
            m = re.search(r"(\d+(?:\.\d+)?)\s*(?:-|to)\s*(\d+(?:\.\d+)?)\s*(?:years?|yrs?)", clean, re.I)
            if m:
                candidates.append((2 if has_context else 1, float(m.group(1)), float(m.group(2)), clean[:220]))
            else:
                candidates.append((2 if has_context else 1, 0.0, 1.0, clean[:220]))
            continue
        for m in re.finditer(
            r"(\d+(?:\.\d+)?)\s*\+?\s*(?:(?:-|to)\s*(\d+(?:\.\d+)?)\s*\+?\s*)?(?:years?|yrs?|yoe)\b",
            clean,
            re.I,
        ):
            low = float(m.group(1))
            high = float(m.group(2)) if m.group(2) else None
            if low > 25.0:
                continue
            prefix = clean[max(0, m.start() - 28) : m.start()]
            if re.search(r"\b(?:up to|less than|under|maximum|max)\b", prefix, re.I):
                high = low
                low = 0.0
            priority = 3 if has_context and low >= 2.0 else (2 if has_context else 0)
            candidates.append((priority, low, high, clean[:220]))
    if not candidates:
        return None, None, ""
    candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
    _, best_low, best_high, quote = candidates[0]
    return best_low, best_high, quote


def extract_quotes(description: str, location: str, source_url: str, source_type: str, observed_at: str) -> list[EvidenceQuote]:
    """Extract concise verbatim evidence quotes with character offsets."""
    quotes: list[EvidenceQuote] = []
    if location:
        quotes.append(
            EvidenceQuote(
                field="location",
                statement=location[:220],
                source_url=source_url,
                source_type=source_type,
                observed_at=observed_at,
            )
        )
    exp_re = re.compile(r"(?:\b\d+\s*(?:-|to|\+)?\s*\d*\s*(?:years?|yrs?|yoe)\b|fresher|graduate)", re.I)
    skill_re = re.compile(r"\b(python|fastapi|langgraph|langchain|mcp|rag|pytorch|sql|docker|kubernetes|aws)\b", re.I)
    remote_re = re.compile(r"\b(remote|hybrid|on-?site|india|bengaluru|bangalore|hyderabad|united states)\b", re.I)
    seen_stmt: set[str] = set()
    pos = 0
    for line in re.split(r"(\r?\n|(?<=[.!?])\s+)", description or ""):
        seg = line.strip()
        start = pos
        pos += len(line)
        if not seg or len(seg) < 12 or seg in seen_stmt:
            continue
        field = None
        if exp_re.search(seg):
            field = "experience"
        elif remote_re.search(seg):
            field = "location_or_work_mode"
        elif skill_re.search(seg):
            field = "skills"
        if field:
            seen_stmt.add(seg)
            quotes.append(
                EvidenceQuote(
                    field=field,
                    statement=seg[:260],
                    source_url=source_url,
                    source_type=source_type,
                    observed_at=observed_at,
                    offset_start=start,
                    offset_end=start + len(line),
                )
            )
        if len(quotes) >= 8:
            break
    return quotes


def normalize_ats_item(board: dict[str, str], raw: dict[str, Any], checked_at: str, *, is_synthetic: bool = False) -> NormalizedPosting | None:
    """Normalize a single Greenhouse, Lever, or Ashby API record into NormalizedPosting."""
    if not isinstance(raw, dict):
        return None
    provider = board["provider"]
    slug = board["slug"]
    key = board["key"]

    if provider == "ashby" and raw.get("isListed") is False:
        return None

    pid = str(raw.get("id") or "").strip()
    if not POSTING_ID_RE.match(pid):
        return None

    if provider == "greenhouse":
        title = re.sub(r"\s+", " ", str(raw.get("title") or "")).strip()[:250]
        location = re.sub(r"\s+", " ", str((raw.get("location") or {}).get("name") or "")).strip()[:300]
        desc = strip_html(str(raw.get("content") or ""))[:16_000]
        apply_url = f"https://job-boards.greenhouse.io/{slug}/jobs/{pid}"
        source_url = apply_url
        posted_at, precision = _iso_from_any(raw.get("first_published") or raw.get("updated_at"))
        company = str(raw.get("company_name") or raw.get("companyName") or slug.replace("-", " ").title()).strip()
        work_mode = normalize_work_mode(raw.get("workplaceType"), location)
        pay_min, pay_max, pay_currency, pay_period = normalize_pay(raw.get("salaryRange"))
    elif provider in {"lever", "lever-eu"}:
        title = re.sub(r"\s+", " ", str(raw.get("text") or "")).strip()[:250]
        cats = raw.get("categories") or {}
        all_locs = cats.get("allLocations") if isinstance(cats.get("allLocations"), list) else []
        loc_str = " / ".join(str(x) for x in all_locs if isinstance(x, str)) or str(cats.get("location") or "")
        location = re.sub(r"\s+", " ", loc_str).strip()[:300]
        desc = (str(raw.get("descriptionPlain") or "").strip() or strip_html(str(raw.get("description") or "")))[:16_000]
        host = ATS_PROVIDERS[provider]["apply_host"]
        apply_url = f"https://{host}/{slug}/{pid}/apply"
        source_url = f"https://{host}/{slug}/{pid}"
        posted_at, precision = _iso_from_any(raw.get("createdAt"))
        company = str(raw.get("companyName") or raw.get("company_name") or slug.replace("-", " ").title()).strip()
        work_mode = normalize_work_mode(raw.get("workplaceType"), location)
        pay_min, pay_max, pay_currency, pay_period = normalize_pay(raw.get("salaryRange"))
    else:  # ashby
        title = re.sub(r"\s+", " ", str(raw.get("title") or "")).strip()[:250]
        location = re.sub(r"\s+", " ", str(raw.get("location") or "")).strip()[:300]
        desc = (str(raw.get("descriptionPlain") or "").strip() or strip_html(str(raw.get("descriptionHtml") or "")))[:16_000]
        apply_url = f"https://jobs.ashbyhq.com/{slug}/{pid}/application"
        source_url = f"https://jobs.ashbyhq.com/{slug}/{pid}"
        posted_at, precision = _iso_from_any(raw.get("publishedAt"))
        company = str(raw.get("companyName") or slug.replace("-", " ").title()).strip()
        work_mode = normalize_work_mode(raw.get("workplaceType"), location)
        pay_min, pay_max, pay_currency, pay_period = normalize_pay(raw.get("compensation"))

    if not title:
        return None
    exp_min, exp_max, exp_raw = extract_experience_bounds(f"{title}\n{desc}")
    comp_id = f"co-{stable_hash(company.lower(), 10)}"
    job_id = f"{key}:{pid}"
    quotes = extract_quotes(desc, location, source_url, f"ats:{provider}", checked_at)

    return NormalizedPosting(
        job_id=job_id,
        source_id=key,
        company_id=comp_id,
        company=company[:150],
        title=title,
        location=location,
        work_mode=work_mode,  # type: ignore[arg-type]
        description=desc,
        official_apply_url=apply_url,
        source_url=source_url,
        requisition_id=pid,
        posted_at=posted_at,
        posted_at_precision=precision,  # type: ignore[arg-type]
        pay_min=pay_min,
        pay_max=pay_max,
        pay_currency=pay_currency,
        pay_period=pay_period,
        experience_min_years=exp_min,
        experience_max_years=exp_max,
        experience_raw=exp_raw,
        listing_verification=ListingVerificationStatus.VERIFIED_OPEN,
        apply_url_verification=ApplyUrlVerificationStatus.VERIFIED_OFFICIAL,
        snapshot_completeness="complete",
        imported=False,
        is_synthetic=is_synthetic,
        quotes=quotes,
    )


async def fetch_ats_board(
    board_input: str,
    *,
    cursor: str | None = None,
    etag: str | None = None,
    last_modified: str | None = None,
    client: httpx.AsyncClient | None = None,
    fixture_mode: bool = False,
    page_limit: int = 100,
) -> dict[str, Any]:
    """Fetch and normalize postings from Greenhouse, Lever, or Ashby (live or fixture)."""
    board = parse_board(board_input)
    provider = board["provider"]
    slug = board["slug"]
    key = board["key"]
    checked_at = utc_now_iso()

    if fixture_mode:
        if provider == "greenhouse":
            payload = synthetic_greenhouse_feeds().get(slug)
            items = payload.get("jobs", []) if isinstance(payload, dict) else None
        elif provider in {"lever", "lever-eu"}:
            items = synthetic_lever_feeds().get(slug)
        else:
            payload = synthetic_ashby_feeds().get(slug)
            items = payload.get("jobs", []) if isinstance(payload, dict) else None
        if items is None:
            return {
                "board_id": key,
                "ok": False,
                "status": 404,
                "error": f"Fixture board {key} not found.",
                "completeness": "partial",
                "postings": [],
                "checked_at": checked_at,
            }
        offset = int(cursor) if cursor and cursor.isdigit() else 0
        sliced = items[offset : offset + page_limit]
        next_cursor = str(offset + page_limit) if offset + page_limit < len(items) else None
        postings = [
            p
            for item in sliced
            if (p := normalize_ats_item(board, item, checked_at, is_synthetic=True)) is not None
        ]
        return {
            "board_id": key,
            "ok": True,
            "status": 200,
            "etag": f'"{key}-v1"',
            "last_modified": None,
            "completeness": "partial" if next_cursor else "complete",
            "next_cursor": next_cursor,
            "postings": [p.model_dump(mode="json") for p in postings],
            "checked_at": checked_at,
        }

    suffix = "/jobs?content=true" if provider == "greenhouse" else "?mode=json" if provider.startswith("lever") else ""
    url = ATS_PROVIDERS[provider]["api"] + slug + suffix
    headers = {"Accept": "application/json", "User-Agent": "AarohJobResearchMCP/2.0"}
    if etag:
        headers["If-None-Match"] = etag
    if last_modified:
        headers["If-Modified-Since"] = last_modified

    owns_client = client is None
    http = client or httpx.AsyncClient()
    try:
        resp = await safe_public_get(
            http,
            url,
            headers=headers,
            timeout=12.0,
            max_bytes=MAX_ATS_BYTES,
            allowed_hosts=ATS_PROVIDERS[provider]["allowed_hosts"],
        )
        if resp.status_code == 304:
            return {
                "board_id": key,
                "ok": True,
                "status": 304,
                "not_modified": True,
                "etag": resp.headers.get("etag") or etag,
                "last_modified": resp.headers.get("last-modified") or last_modified,
                "completeness": "complete",
                "next_cursor": None,
                "postings": [],
                "checked_at": checked_at,
            }
        if resp.status_code != 200:
            retry_after = resp.headers.get("retry-after")
            return {
                "board_id": key,
                "ok": False,
                "status": resp.status_code,
                "retry_after": retry_after,
                "error": f"HTTP {resp.status_code} from {provider}",
                "completeness": "partial",
                "postings": [],
                "checked_at": checked_at,
            }
        data = resp.json()
        raw_items = data.get("jobs") if provider in {"greenhouse", "ashby"} and isinstance(data, dict) else data
        if not isinstance(raw_items, list):
            return {
                "board_id": key,
                "ok": False,
                "status": 502,
                "error": "Unexpected ATS JSON payload structure.",
                "completeness": "partial",
                "postings": [],
                "checked_at": checked_at,
            }
        offset = int(cursor) if cursor and cursor.isdigit() else 0
        sliced = raw_items[offset : offset + page_limit]
        next_cursor = str(offset + page_limit) if offset + page_limit < len(raw_items) else None
        postings = [
            p
            for item in sliced
            if (p := normalize_ats_item(board, item, checked_at, is_synthetic=False)) is not None
        ]
        return {
            "board_id": key,
            "ok": True,
            "status": 200,
            "etag": resp.headers.get("etag"),
            "last_modified": resp.headers.get("last-modified"),
            "completeness": "partial" if next_cursor else "complete",
            "next_cursor": next_cursor,
            "postings": [p.model_dump(mode="json") for p in postings],
            "checked_at": checked_at,
        }
    except Exception as exc:
        return {
            "board_id": key,
            "ok": False,
            "status": 0,
            "error": str(exc),
            "completeness": "partial",
            "postings": [],
            "checked_at": checked_at,
        }
    finally:
        if owns_client:
            await http.aclose()


class _CareerHtmlParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.links: list[dict[str, str]] = []
        self.jsonld_blocks: list[str] = []
        self._cur_href: str | None = None
        self._cur_text: list[str] = []
        self._in_jsonld = False
        self._jsonld_buf: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        if tag == "a" and attr_map.get("href"):
            self._cur_href = attr_map["href"]
            self._cur_text = []
        elif tag == "iframe" and attr_map.get("src"):
            self.links.append({"href": attr_map["src"], "text": ""})
        elif tag == "link" and "next" in (attr_map.get("rel") or "").lower().split() and attr_map.get("href"):
            self.links.append({"href": attr_map["href"], "text": "Next"})
        elif tag == "script" and (attr_map.get("type") or "").lower() == "application/ld+json":
            self._in_jsonld = True
            self._jsonld_buf = []

    def handle_data(self, data: str) -> None:
        if self._cur_href is not None:
            self._cur_text.append(data)
        if self._in_jsonld:
            self._jsonld_buf.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self._cur_href is not None:
            self.links.append({"href": self._cur_href, "text": "".join(self._cur_text).strip()})
            self._cur_href = None
            self._cur_text = []
        elif tag == "script" and self._in_jsonld:
            self.jsonld_blocks.append("".join(self._jsonld_buf))
            self._in_jsonld = False
            self._jsonld_buf = []


def extract_career_page_evidence(
    html_text: str,
    page_url: str,
    *,
    company_id: str,
    company_name: str,
    is_synthetic: bool = False,
) -> dict[str, Any]:
    """Extract official ATS links, JSON-LD JobPostings, and employer-published contacts."""
    parser = _CareerHtmlParser()
    parser.feed(html_text or "")
    checked_at = utc_now_iso()
    domain = extract_registrable_domain(page_url)

    discovered_boards: list[str] = []
    contact_urls: list[str] = []
    contacts: list[ContactChannel] = []
    seen_contact_vals: set[str] = set()

    for link in parser.links:
        href = (link.get("href") or "").strip()
        if href.lower().startswith("mailto:"):
            addr = href[7:].split("?")[0].strip().lower()
            if "@" in addr and addr not in seen_contact_vals:
                seen_contact_vals.add(addr)
                contacts.append(
                    ContactChannel(
                        contact_id=f"ct-{stable_hash(company_id + addr, 12)}",
                        company_id=company_id,
                        channel_type="careers_email" if any(k in addr for k in ("career", "job", "hire", "talent", "recruit")) else "email",
                        channel_value=addr,
                        provenance="employer_published",
                        source_url=page_url,
                        checked_at=checked_at,
                    )
                )
            continue

        resolved = urljoin(page_url, href)
        try:
            board = parse_board(resolved)
            if board["key"] not in discovered_boards:
                discovered_boards.append(board["key"])
            continue
        except ValueError:
            pass

        if is_public_http_url(resolved) and extract_registrable_domain(resolved) == domain:
            text_l = (link.get("text") or "").lower()
            if any(w in resolved.lower() or w in text_l for w in ("contact", "recruiting", "hiring", "team")):
                if resolved not in contact_urls:
                    contact_urls.append(resolved)
                if "contact" in resolved.lower() and "form" in text_l and resolved not in seen_contact_vals:
                    seen_contact_vals.add(resolved)
                    contacts.append(
                        ContactChannel(
                            contact_id=f"ct-{stable_hash(company_id + resolved, 12)}",
                            company_id=company_id,
                            channel_type="recruiting_form",
                            channel_value=resolved,
                            provenance="employer_published",
                            source_url=page_url,
                            checked_at=checked_at,
                        )
                    )

    postings: list[NormalizedPosting] = []
    for block in parser.jsonld_blocks:
        try:
            parsed = json.loads(block)
        except ValueError:
            continue
        items = parsed if isinstance(parsed, list) else [parsed]
        for item in items:
            if not isinstance(item, dict):
                continue
            graph = item.get("@graph")
            candidates = graph if isinstance(graph, list) else [item]
            for obj in candidates:
                if not isinstance(obj, dict):
                    continue
                if str(obj.get("@type") or "").lower() != "jobposting":
                    continue
                title = str(obj.get("title") or "").strip()[:250]
                raw_url = str(obj.get("url") or page_url).strip()
                if not title or not is_public_http_url(raw_url):
                    continue
                desc = strip_html(str(obj.get("description") or ""))[:16_000]
                loc_obj = obj.get("jobLocation") or {}
                if isinstance(loc_obj, list) and loc_obj:
                    loc_obj = loc_obj[0]
                addr = (loc_obj.get("address") or {}) if isinstance(loc_obj, dict) else {}
                if not isinstance(addr, dict):
                    addr = {}
                loc_parts = [addr.get("addressLocality"), addr.get("addressRegion"), addr.get("addressCountry")]
                location = ", ".join(str(x).strip() for x in loc_parts if x)
                posted_at, precision = _iso_from_any(obj.get("datePosted"))
                org = obj.get("hiringOrganization")
                org_name = str((org.get("name") if isinstance(org, dict) else org) or company_name).strip()
                exp_min, exp_max, exp_raw = extract_experience_bounds(f"{title}\n{desc}")
                job_id = f"employer:{domain}:{stable_hash(raw_url, 12)}"
                quotes = extract_quotes(desc, location, raw_url, "employer_jsonld", checked_at)
                postings.append(
                    NormalizedPosting(
                        job_id=job_id,
                        source_id=f"web:{domain}",
                        company_id=company_id,
                        company=org_name,
                        company_domain=domain,
                        title=title,
                        location=location,
                        work_mode=normalize_work_mode(str(obj.get("jobLocationType") or ""), location),  # type: ignore[arg-type]
                        description=desc,
                        official_apply_url=raw_url,
                        source_url=page_url,
                        posted_at=posted_at,
                        posted_at_precision=precision,  # type: ignore[arg-type]
                        experience_min_years=exp_min,
                        experience_max_years=exp_max,
                        experience_raw=exp_raw,
                        listing_verification=ListingVerificationStatus.VERIFIED_OPEN,
                        apply_url_verification=ApplyUrlVerificationStatus.VERIFIED_OFFICIAL,
                        snapshot_completeness="complete",
                        is_synthetic=is_synthetic,
                        quotes=quotes,
                    )
                )

    return {
        "discovered_boards": discovered_boards,
        "contact_urls": contact_urls[:4],
        "contacts": contacts,
        "postings": postings,
        "links": parser.links,
    }
