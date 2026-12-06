"""SSRF-safe URL validation and HTTP(S) fetching."""

from __future__ import annotations

import ipaddress
import re
import socket
import urllib.parse
from dataclasses import dataclass
from typing import Callable

import requests

DOMAIN_RE = re.compile(
    r"^(?:[a-zA-Z0-9-]+\.)+[a-zA-Z]{2,}(?::\d{1,5})?(?:[/?#].*)?$"
)


class FetchError(Exception):
    """Raised when a URL is blocked or cannot be fetched."""


@dataclass(frozen=True)
class FetchResult:
    url: str
    status: int
    content_type: str
    body: bytes
    encoding: str


def looks_like_url(text: str) -> bool:
    """Return True if user input looks like a web address rather than a search query."""
    s = text.strip()
    if not s or " " in s:
        return False
    low = s.lower()
    if low.startswith(("http://", "https://")):
        return True
    return bool(DOMAIN_RE.match(s))


def normalize_url(raw: str) -> str:
    """Validate and normalize an http(s) URL."""
    s = raw.strip()
    if not s:
        raise FetchError("Empty URL.")
    if "://" not in s:
        if s.startswith("//"):
            s = "https:" + s
        elif ":" in s.split("/", 1)[0] and not DOMAIN_RE.match(s):
            raise FetchError("Only http and https URLs are allowed.")
        else:
            s = "https://" + s
    parsed = urllib.parse.urlsplit(s)
    scheme = parsed.scheme.lower()
    if scheme not in {"http", "https"}:
        raise FetchError("Only http and https URLs are allowed.")
    if not parsed.hostname:
        raise FetchError("Missing hostname.")
    if parsed.username or parsed.password:
        raise FetchError("URLs with embedded credentials are not allowed.")
    if parsed.port is not None and not (1 <= parsed.port <= 65535):
        raise FetchError("Invalid port number.")
    # Rebuild without fragment
    return urllib.parse.urlunsplit(
        (scheme, parsed.netloc, parsed.path or "/", parsed.query, "")
    )


def is_public_ip(ip_text: str) -> bool:
    """Return True only if ip_text is a globally routable public IP address."""
    try:
        ip = ipaddress.ip_address(ip_text)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return bool(
        ip.is_global
        and not ip.is_private
        and not ip.is_loopback
        and not ip.is_link_local
        and not ip.is_multicast
        and not ip.is_reserved
        and not ip.is_unspecified
    )


def check_host_allowed(
    hostname: str,
    allow_private: bool = False,
    resolver: Callable[..., list] | None = None,
) -> None:
    """Resolve hostname and reject private/internal IP addresses."""
    host = hostname.strip().rstrip(".").lower()
    if not host:
        raise FetchError("Missing hostname.")
    if not allow_private and host in {"localhost", "localhost.localdomain"}:
        raise FetchError("Private or local addresses are blocked.")

    # Direct IP literal check first
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        if not allow_private and not is_public_ip(host):
            raise FetchError("Private or local addresses are blocked.")
        return

    lookup = resolver or socket.getaddrinfo
    try:
        infos = lookup(host, None, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise FetchError(f"Could not resolve host: {host}") from exc
    if not infos:
        raise FetchError(f"Could not resolve host: {host}")

    if not allow_private:
        for info in infos:
            ip_str = info[4][0]
            if not is_public_ip(ip_str):
                raise FetchError("Private or local addresses are blocked.")


def _extract_charset(content_type: str) -> str:
    for part in content_type.split(";")[1:]:
        part = part.strip()
        if part.lower().startswith("charset="):
            return part.split("=", 1)[1].strip().strip('"').strip("'")
    return ""


def safe_fetch(
    raw_url: str,
    *,
    timeout: int = 10,
    max_bytes: int = 2 * 1024 * 1024,
    max_redirects: int = 5,
    allow_private: bool = False,
    user_agent: str = "Mozilla/5.0 (compatible; web2wap/0.1)",
    accept: str = "text/html,application/xhtml+xml,text/plain;q=0.9,*/*;q=0.5",
    session: requests.Session | None = None,
    resolver: Callable[..., list] | None = None,
) -> FetchResult:
    """Fetch a URL safely, validating every redirect hop and enforcing size limits."""
    url = normalize_url(raw_url)
    sess = session or requests.Session()
    headers = {
        "User-Agent": user_agent,
        "Accept": accept,
        "Accept-Language": "en-GB,en;q=0.9",
    }

    for _ in range(max_redirects + 1):
        parsed = urllib.parse.urlsplit(url)
        check_host_allowed(
            parsed.hostname or "",
            allow_private=allow_private,
            resolver=resolver,
        )
        try:
            resp = sess.get(
                url,
                headers=headers,
                timeout=timeout,
                allow_redirects=False,
                stream=True,
            )
        except requests.RequestException as exc:
            raise FetchError(f"Connection failed: {exc.__class__.__name__}") from exc

        try:
            if resp.status_code in {301, 302, 303, 307, 308}:
                loc = resp.headers.get("Location", "").strip()
                if not loc:
                    raise FetchError("Redirect missing Location header.")
                url = normalize_url(urllib.parse.urljoin(url, loc))
                continue

            if resp.status_code >= 400:
                raise FetchError(f"Remote site returned HTTP {resp.status_code}.")

            clen = resp.headers.get("Content-Length", "").strip()
            if clen.isdigit() and int(clen) > max_bytes:
                raise FetchError("Remote page is too large.")

            chunks: list[bytes] = []
            total = 0
            for chunk in resp.iter_content(chunk_size=16384):
                if not chunk:
                    continue
                total += len(chunk)
                if total > max_bytes:
                    raise FetchError("Remote page is too large.")
                chunks.append(chunk)

            ctype = resp.headers.get("Content-Type", "application/octet-stream")
            encoding = _extract_charset(ctype) or resp.apparent_encoding or "utf-8"
            return FetchResult(
                url=url,
                status=resp.status_code,
                content_type=ctype.split(";", 1)[0].strip().lower(),
                body=b"".join(chunks),
                encoding=encoding,
            )
        finally:
            resp.close()

    raise FetchError("Too many redirects.")
