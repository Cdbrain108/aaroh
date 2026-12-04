"""Public job URLs only; validate each redirect before fetching untrusted leads."""
from __future__ import annotations

import asyncio
import ipaddress
import socket
from urllib.parse import urlsplit, urljoin


def public_job_url(url: str) -> bool:
    try:
        parts = urlsplit(str(url))
        host = (parts.hostname or "").lower().rstrip(".")
        if (parts.scheme not in {"http", "https"} or not host or parts.username or parts.password
                or parts.port not in {None, 80, 443} or "\\" in str(url)
                or host == "localhost" or host.endswith((".localhost", ".local", ".internal"))):
            return False
        try:
            return ipaddress.ip_address(host).is_global
        except ValueError:
            return "." in host
    except ValueError:
        return False


async def public_get(client, url: str, **kwargs):
    for _ in range(6):
        if not public_job_url(url):
            raise ValueError("Job link must point to a public website.")
        host = urlsplit(url).hostname
        # DNS is checked as well as literal IPs (including on every redirect).
        addresses = await asyncio.to_thread(socket.getaddrinfo, host, None)
        if not addresses or any(not ipaddress.ip_address(a[4][0]).is_global for a in addresses):
            raise ValueError("Job link resolved to a non-public address.")
        response = await client.get(url, follow_redirects=False, **kwargs)
        if response.status_code not in {301, 302, 303, 307, 308}:
            return response
        url = urljoin(str(response.url), response.headers.get("location", ""))
    raise ValueError("Too many job-link redirects.")
