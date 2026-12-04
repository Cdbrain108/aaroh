"""Bounded, read-only discovery on public career sites selected in Aaroh."""
from __future__ import annotations

import asyncio
import re
from collections import deque
from collections.abc import Awaitable, Callable
from fnmatch import fnmatchcase
from urllib.parse import unquote, urldefrag, urljoin, urlsplit

import httpx

from aaroh.ats_adapters import extract_career_page_evidence, fetch_ats_board, parse_board, strip_html
from aaroh.models import utc_now_iso
from aaroh.safety import extract_registrable_domain, is_public_http_url, resolve_public_addresses

USER_AGENT = "AarohJobResearchMCP"
MAX_SITES = 6
MAX_PAGES_PER_SITE = 4
MAX_BODY_BYTES = 1_000_000
MANUAL_DOMAINS = {"linkedin.com", "indeed.com", "indeed.co.in", "naukri.com", "wellfound.com",
                  "foundit.in", "cutshort.io", "instahyre.com", "glassdoor.com", "glassdoor.co.in"}
CAREER_LINK = re.compile(r"\b(?:careers?|jobs?|vacanc(?:y|ies)|openings|positions|recruitment|hiring)\b", re.I)
SKIP_LINK = re.compile(r"\b(?:login|sign[- ]?(?:in|up)|register|privacy|terms|logout|apply|search)\b", re.I)


def public_site(value: str) -> str:
    value = value.strip()
    try:
        url = urldefrag(value if "://" in value else "https://" + value).url
        if is_public_http_url(url):
            parsed = httpx.URL(url)
            host = parsed.host
            if host and re.fullmatch(r"[a-z0-9.-]+", parsed.raw_host.decode()) and re.search(r"[a-z]", host.split(".")[-1], re.I):
                return str(parsed) if urlsplit(str(parsed)).path else str(parsed.copy_with(path="/"))
    except (ValueError, httpx.InvalidURL):
        pass
    raise ValueError("Enter a public career domain or an HTTP(S) careers page.")


def manual_portal(url: str) -> bool:
    host = extract_registrable_domain(url)
    return any(host == domain or host.endswith("." + domain) for domain in MANUAL_DOMAINS)


async def fetch_page(
    client: httpx.AsyncClient, url: str, allowed_hosts: set[str], *, robots: bool = False,
    allowed_path: Callable[[str], Awaitable[bool]] | None = None,
) -> tuple[int, str, str]:
    """Fetch one URL with bounds, validating and pinning the address at each redirect."""
    for _ in range(4):
        url = public_site(url)
        parsed = httpx.URL(url)
        host = parsed.raw_host.decode()
        if host not in allowed_hosts:
            raise ValueError("The site redirected outside the selected domain.")
        if allowed_path and not await allowed_path(url):
            raise ValueError("A page was skipped under the site's robots.txt rules.")
        addresses = await resolve_public_addresses(url)
        # Each request uses a fresh connection. Retain the original TLS identity and HTTP Host.
        address = next((ip for ip in addresses if ":" not in ip), addresses[0])
        headers = {"Host": parsed.netloc.decode(), "User-Agent": USER_AGENT, "Accept-Encoding": "identity"}
        async with client.stream("GET", parsed.copy_with(host=address), headers=headers,
                                 extensions={"sni_hostname": host}, follow_redirects=False) as response:
            status = response.status_code
            if status in {301, 302, 303, 307, 308} and response.headers.get("location"):
                url = urljoin(url, response.headers["location"])
                continue
            if status != 200:
                return status, url, ""
            media_type = response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
            allowed_type = {"text/plain", ""} if robots else {"text/html", "application/xhtml+xml", ""}
            if media_type not in allowed_type:
                raise ValueError("The server did not return a supported text page.")
            size = response.headers.get("content-length", "")
            if size.isdecimal() and int(size) > MAX_BODY_BYTES:
                raise ValueError("The page exceeds the scan size limit.")
            if response.headers.get("content-encoding", "identity").lower() != "identity":
                raise ValueError("The server ignored the uncompressed response request.")
            body = bytearray()
            async for chunk in response.aiter_bytes():
                body.extend(chunk)
                if len(body) > MAX_BODY_BYTES:
                    raise ValueError("The page exceeds the scan size limit.")
            try:
                return status, url, body.decode(response.encoding or "utf-8", errors="replace")
            except LookupError:
                return status, url, body.decode("utf-8", errors="replace")
    raise ValueError("The site exceeded the redirect limit.")


def robots_allows(body: str, url: str) -> bool:
    """Evaluate the most specific user-agent group and matching path directives."""
    groups: list[tuple[list[str], list[tuple[bool, str]]]] = []
    agents: list[str] = []
    rules: list[tuple[bool, str]] = []
    has_directive = False
    for line in body.splitlines():
        field, _, raw = line.partition("#")[0].partition(":")
        field, value = field.strip().lower(), raw.strip()
        if field == "user-agent" and value:
            if has_directive:
                groups.append((agents, rules))
                agents, rules, has_directive = [], [], False
            agents.append(value.lower())
        elif agents and field in {"allow", "disallow"}:
            has_directive = True
            if value.startswith("/"):
                rules.append((field == "allow", unquote(value)))
    groups.append((agents, rules))

    product = USER_AGENT.lower()
    applicable = [(max((0 if item == "*" else len(item) for item in names
                        if item == "*" or item == product), default=-1), values) for names, values in groups]
    most_specific = max(score for score, _ in applicable)
    if most_specific < 0:
        return True
    path = unquote(httpx.URL(url).raw_path.decode("ascii"))
    matches = []
    for score, values in applicable:
        if score != most_specific:
            continue
        for permit, rule in values:
            exact = rule.endswith("$")
            if exact:
                rule = rule[:-1]
            pattern = "".join({"?": "[?]", "[": "[[]"}.get(char, char) for char in rule)
            if fnmatchcase(path, pattern if exact else pattern + "*"):
                matches.append((len(rule.replace("*", "")), permit))
    return max(matches)[1] if matches else True


def career_links(page_url: str, links: list[dict[str, str]]) -> list[str]:
    candidates = {}
    for link in links:
        try:
            url = public_site(urljoin(page_url, link["href"]))
        except ValueError:
            continue
        if extract_registrable_domain(url) != extract_registrable_domain(page_url):
            continue
        parsed = urlsplit(url)
        label = link["text"].strip()
        signal = f"{parsed.path} {label}"
        if SKIP_LINK.search(signal) or re.search(r"\.(pdf|docx?|zip|png|xml)$", parsed.path, re.I):
            continue
        next_page = label.lower() in {"next", "next page", "more jobs", "view more", "load more", "›", "»"}
        if next_page or CAREER_LINK.search(signal):
            # Prefer a careers landing page before listings, then favor explicit pagination.
            candidates[url] = 0 if parsed.path.rstrip("/").lower() in {"/careers", "/jobs"} else 1 if next_page else 2
    return sorted(candidates, key=candidates.get)


async def crawl_site(url: str, *, name: str = "", fixture: bool = False) -> dict:
    result = {"url": url, "pages": [], "postings": [], "boards": [], "issues": []}
    if manual_portal(url):
        result["issues"].append("Use Add Portal Link to review a listing from this site.")
        return result
    try:
        board = parse_board(url)["key"]
    except ValueError:
        board = None

    try:
        async with asyncio.timeout(16), httpx.AsyncClient(
            trust_env=False, timeout=5.0, limits=httpx.Limits(max_keepalive_connections=0)
        ) as client:
            if board:
                result["boards"].append(board)
            else:
                await crawl_html(client, result, name=name, fixture=fixture)
            for key in result["boards"][:2]:
                ats = await fetch_ats_board(key, client=client, fixture_mode=fixture)
                if ats.get("ok"):
                    result["postings"].extend({**post, "last_checked_at": ats["checked_at"]} for post in ats["postings"])
                    if ats.get("next_cursor"):
                        result["issues"].append(f"{key} returned a partial board.")
                else:
                    result["issues"].append(f"Could not read the {key} board.")
    except (TimeoutError, OSError, httpx.HTTPError, ValueError) as exc:
        message = str(exc) if isinstance(exc, ValueError) else "The site could not be reached within the scan limits."
        result["issues"].append(message)
    return result


async def crawl_html(client: httpx.AsyncClient, result: dict, *, name: str, fixture: bool) -> None:
    root = result["url"]
    host = extract_registrable_domain(root)
    if fixture:
        from aaroh.fixtures import synthetic_employer_pages
        fixture_pages = synthetic_employer_pages()
        if root not in fixture_pages:
            result["issues"].append("The demo can only scan its synthetic employer pages and boards.")
            return
    allowed = {httpx.URL(root).raw_host.decode()}
    allowed.update({host, "www." + host})
    robot_rules: dict[str, str | None] = {}

    async def allowed_path(url: str) -> bool:
        parsed = urlsplit(url)
        origin = f"{parsed.scheme}://{parsed.netloc}"
        if origin not in robot_rules:
            status, _, body = await fetch_page(client, origin + "/robots.txt", allowed, robots=True)
            robot_rules[origin] = body if status in {200, 404, 410} else None
            if robot_rules[origin] is None:
                result["issues"].append(f"Could not confirm crawl permission (robots.txt returned HTTP {status}).")
        rules = robot_rules[origin]
        return rules is not None and robots_allows(rules, url)

    queue = deque([root])
    visited, seen_boards = set(), set()
    while queue and len(visited) < MAX_PAGES_PER_SITE:
        url = queue.popleft()
        if url in visited:
            continue
        visited.add(url)
        if fixture:
            final, body = url, fixture_pages.get(url, "")
            status = 200 if body else 404
        else:
            try:
                status, final, body = await fetch_page(client, url, allowed, allowed_path=allowed_path)
            except ValueError as exc:
                result["issues"].append(str(exc))
                continue
            except (OSError, httpx.HTTPError):
                result["issues"].append("A page could not be read within the scan limits.")
                continue
        if status != 200:
            result["issues"].append(f"A page returned HTTP {status}.")
            continue
        if any(page["url"] == final for page in result["pages"]):
            continue
        title_match = re.search(r"<title\b[^>]*>(.*?)</title\s*>", body, re.I | re.S)
        result["pages"].append({"url": final, "title": (strip_html(title_match[1]) if title_match else name or host)[:180],
                                "text": strip_html(body)[:10_000], "checked_at": utc_now_iso()})
        evidence = extract_career_page_evidence(body, final, company_id=f"web:{host}", company_name=name or host,
                                                is_synthetic=fixture)
        for post in evidence["postings"][:24]:
            # A structured listing can outlive the vacancy. Expose the observed page for review.
            result["postings"].append({**post.model_dump(mode="json"), "posting_url": post.official_apply_url,
                                       "official_apply_url": "",
                                       "listing_verification": "unverified_lead",
                                       "apply_url_verification": "unverified", "last_checked_at": utc_now_iso(),
                                       "snapshot_completeness": "lead_only"})
        for key in evidence["discovered_boards"]:
            if key not in seen_boards:
                seen_boards.add(key)
                result["boards"].append(key)
        queue.extend(link for link in career_links(final, evidence["links"])[:20] if link not in visited)
