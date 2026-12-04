"""Web, URL, SSRF, canonicalization, and spreadsheet-injection safety guards."""
from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import re
import socket
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit, urlunsplit

import httpx

TRACKING_QUERY_PARAMS = {
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
    "utm_id", "fbclid", "gclid", "mc_cid", "mc_eid", "ref", "refid",
    "trk", "trackingid", "refcode", "midtoken", "source", "origin", "gh_src",
}

ALLOWED_PORTAL_OR_WEB_SCHEMES = {"https"}
ALLOWED_PUBLIC_FETCH_SCHEMES = {"http", "https"}
FORMULA_PREFIX_RE = re.compile(r"^(?:[\t\r\n]|\s*[=+\-@＝＋－＠])")


def neutralize_spreadsheet_cell(value: object) -> str:
    """Prevent CSV/Excel formula injection while keeping empty values safe."""
    text = "" if value is None else str(value)
    if FORMULA_PREFIX_RE.match(text):
        return "'" + text
    return text


def is_public_http_url(url: str, *, https_only: bool = False) -> bool:
    """Return True if *url* is a public, non-credentialed HTTP(S) URL."""
    if not url or not isinstance(url, str):
        return False
    raw = url.strip()
    if len(raw) > 2048 or "\\" in raw:
        return False
    try:
        parts = urlsplit(raw)
        port = parts.port
    except ValueError:
        return False
    schemes = ALLOWED_PORTAL_OR_WEB_SCHEMES if https_only else ALLOWED_PUBLIC_FETCH_SCHEMES
    host = (parts.hostname or "").lower().rstrip(".")
    if (
        parts.scheme.lower() not in schemes
        or not host
        or parts.username
        or parts.password
        or port not in {None, 80, 443}
        or host == "localhost"
        or host.endswith((".localhost", ".local", ".internal", ".arpa"))
    ):
        return False
    try:
        ip = ipaddress.ip_address(host)
        return ip.is_global and not ip.is_multicast
    except ValueError:
        return "." in host


def extract_registrable_domain(url_or_domain: str) -> str:
    """Extract normalized lowercase domain without leading www."""
    text = (url_or_domain or "").strip().lower()
    if "://" in text:
        try:
            text = urlsplit(text).hostname or ""
        except ValueError:
            return ""
    text = text.rstrip(".")
    if text.startswith("www."):
        text = text[4:]
    return text


def canonicalize_url(url: str) -> str:
    """Normalize scheme/host and drop known tracking query parameters."""
    if not url:
        return ""
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return url.strip()
    host = (parts.hostname or "").lower().rstrip(".")
    if host.startswith("www."):
        host = host[4:]
    netloc = host if parts.port is None else f"{host}:{parts.port}"
    query_map = parse_qs(parts.query, keep_blank_values=False)
    kept = {
        k: v
        for k, v in query_map.items()
        if k.lower() not in TRACKING_QUERY_PARAMS and not k.lower().startswith("utm_")
    }
    query = urlencode(sorted(kept.items()), doseq=True)
    path = parts.path.rstrip("/") or "/"
    return urlunsplit((parts.scheme.lower(), netloc, path, query, ""))


def stable_hash(text: str, length: int = 24) -> str:
    """Return deterministic SHA-256 prefix."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:length]


async def assert_resolves_public(url: str) -> None:
    """Resolve DNS and reject private, loopback, link-local, or reserved IPs."""
    await resolve_public_addresses(url)


async def resolve_public_addresses(url: str) -> list[str]:
    """Return validated DNS answers so a caller can connect to a checked IP."""
    if not is_public_http_url(url):
        raise ValueError(f"Blocked non-public URL: {url}")
    host = urlsplit(url).hostname or ""
    if host.endswith(".example"):
        raise ValueError(f"Reserved .example host cannot be fetched over network: {host}")
    try:
        return [str(ipaddress.ip_address(host))]
    except ValueError:
        pass
    infos = await asyncio.to_thread(socket.getaddrinfo, host, None)
    if not infos:
        raise ValueError(f"Could not resolve host: {host}")
    addresses = list(dict.fromkeys(info[4][0] for info in infos))
    for ip_str in addresses:
        ip = ipaddress.ip_address(ip_str)
        if not ip.is_global or ip.is_multicast:
            raise ValueError(f"Blocked non-global resolution {ip_str} for {host}")
    return addresses


async def safe_public_get(
    client_or_url: httpx.AsyncClient | str,
    url: str | None = None,
    *,
    headers: dict[str, str] | None = None,
    timeout: float = 12.0,
    max_bytes: int = 5_000_000,
    max_redirects: int = 5,
    allowed_hosts: set[str] | None = None,
) -> httpx.Response:
    """Perform a public HTTP GET verifying TLS, host allowlist, redirects, and payload size."""
    if isinstance(client_or_url, str):
        async with httpx.AsyncClient(trust_env=False) as client:
            return await safe_public_get(
                client,
                client_or_url,
                headers=headers,
                timeout=timeout,
                max_bytes=max_bytes,
                max_redirects=max_redirects,
                allowed_hosts=allowed_hosts,
            )
    if not url:
        raise ValueError("Public URL must not be empty.")
    client = client_or_url
    current = url
    for _ in range(max_redirects + 1):
        await assert_resolves_public(current)
        host = (urlsplit(current).hostname or "").lower()
        if allowed_hosts is not None and host not in allowed_hosts:
            raise ValueError(f"Host {host} is not in the approved allowlist.")
        async with client.stream(
            "GET",
            current,
            headers=headers,
            timeout=timeout,
            follow_redirects=False,
        ) as resp:
            if resp.status_code in {301, 302, 303, 307, 308}:
                loc = resp.headers.get("location", "")
                if not loc:
                    raise ValueError("Redirect missing location header.")
                current = urljoin(str(resp.url), loc)
                continue
            content_len = resp.headers.get("content-length")
            if content_len and content_len.isdigit() and int(content_len) > max_bytes:
                raise ValueError("Response exceeded maximum allowed payload size.")
            chunks: list[bytes] = []
            total = 0
            async for chunk in resp.aiter_bytes():
                total += len(chunk)
                if total > max_bytes:
                    raise ValueError("Response body exceeded maximum allowed payload size.")
                chunks.append(chunk)
            return httpx.Response(
                status_code=resp.status_code,
                headers=resp.headers,
                content=b"".join(chunks),
                request=resp.request,
            )
    raise ValueError("Too many redirects while fetching public URL.")


def redact_secrets(text: str) -> str:
    """Redact common bearer tokens, API keys, and query credentials from telemetry/log strings."""
    if not text:
        return ""
    patterns = [
        (r"Bearer\s+[A-Za-z0-9._\-]{8,}", "Bearer [REDACTED]"),
        (r"([?&](?:api_key|token|key|secret|password)=)[^&\s\"']+", r"\1[REDACTED]"),
        (r"(?:tvly|fc|sk|gsk|xai|AIza)[A-Za-z0-9_\-]{8,}", "[REDACTED_KEY]"),
    ]
    cleaned = text
    for pat, repl in patterns:
        cleaned = re.sub(pat, repl, cleaned, flags=re.I)
    return cleaned
