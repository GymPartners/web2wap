"""SSRF-safe URL validation, DNS-pinned fetching, TLS 1.2+, and size/time limits."""

from __future__ import annotations

import ipaddress
import os
import re
import socket
import ssl
import time
import urllib.parse
from dataclasses import dataclass
from typing import Callable, Iterable

import certifi
import requests
import requests.adapters
from urllib3.util import parse_url as urllib3_parse_url

DOMAIN_RE = re.compile(
    r"^(?:[a-zA-Z0-9-]+\.)+[a-zA-Z]{2,}(?::\d{1,5})?(?:[/?#].*)?$"
)
CTRL_OR_WS_RE = re.compile(r"[\x00-\x20\x7f]")
DEFAULT_ALLOWED_PORTS = (80, 443)
_DEPRECATED_6TO4_RELAY = ipaddress.ip_network("192.88.99.0/24")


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
    if not s or any(ch.isspace() for ch in s):
        return False
    low = s.lower()
    if low.startswith(("http://", "https://")):
        return True
    return bool(DOMAIN_RE.match(s))


def normalize_url(
    raw: str,
    *,
    allowed_ports: Iterable[int] | None = DEFAULT_ALLOWED_PORTS,
) -> str:
    """Validate and normalize an http(s) URL, preventing parser differentials."""
    s = raw.strip()
    if not s:
        raise FetchError("Empty URL.")
    if "\\" in s or CTRL_OR_WS_RE.search(s):
        raise FetchError("Invalid characters in URL.")

    if "://" not in s:
        if s.startswith("//"):
            s = "https:" + s
        elif ":" in s.split("/", 1)[0] and not DOMAIN_RE.match(s):
            raise FetchError("Only http and https URLs are allowed.")
        else:
            s = "https://" + s

    try:
        parsed = urllib.parse.urlsplit(s)
        hostname = parsed.hostname
        port = parsed.port
    except ValueError as exc:
        raise FetchError("Invalid URL.") from exc

    scheme = parsed.scheme.lower()
    if scheme not in {"http", "https"}:
        raise FetchError("Only http and https URLs are allowed.")
    if not hostname:
        raise FetchError("Missing hostname.")
    if "@" in parsed.netloc or parsed.username or parsed.password:
        raise FetchError("URLs with embedded credentials are not allowed.")
    if port is not None and not (1 <= port <= 65535):
        raise FetchError("Invalid port number.")

    effective_port = port if port is not None else (443 if scheme == "https" else 80)
    if allowed_ports is not None and effective_port not in set(allowed_ports):
        raise FetchError(f"Port {effective_port} is not allowed.")

    normalized = urllib.parse.urlunsplit(
        (scheme, parsed.netloc, parsed.path or "/", parsed.query, "")
    )

    # Confirm urllib3 parses the exact same host (blocks parser differentials)
    try:
        u3 = urllib3_parse_url(normalized)
    except Exception as exc:
        raise FetchError("Invalid URL.") from exc
    u3_host = (u3.host or "").strip("[]").lower()
    if u3_host != hostname.lower():
        raise FetchError("Invalid hostname in URL.")

    return normalized


def is_public_ip(ip_text: str) -> bool:
    """Return True only if ip_text is a globally routable public IP address."""
    try:
        ip = ipaddress.ip_address(ip_text)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if isinstance(ip, ipaddress.IPv4Address) and ip in _DEPRECATED_6TO4_RELAY:
        return False
    return bool(
        ip.is_global
        and not ip.is_private
        and not ip.is_loopback
        and not ip.is_link_local
        and not ip.is_multicast
        and not ip.is_reserved
        and not ip.is_unspecified
        and not getattr(ip, "is_site_local", False)
    )


def check_host_allowed(
    hostname: str,
    allow_private: bool = False,
    resolver: Callable[..., list] | None = None,
) -> list[str]:
    """Resolve hostname, reject private/internal IPs, and return validated IPs."""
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
        return [host]

    lookup = resolver or socket.getaddrinfo
    try:
        infos = lookup(host, None, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise FetchError(f"Could not resolve host: {host}") from exc
    if not infos:
        raise FetchError(f"Could not resolve host: {host}")

    ipv4: list[str] = []
    ipv6: list[str] = []
    for info in infos:
        ip_str = info[4][0]
        if not allow_private and not is_public_ip(ip_str):
            raise FetchError("Private or local addresses are blocked.")
        if ":" in ip_str:
            if ip_str not in ipv6:
                ipv6.append(ip_str)
        else:
            if ip_str not in ipv4:
                ipv4.append(ip_str)
    # Prefer IPv4 first when dual-stack for better compatibility on IPv4-only hosts
    return ipv4 + ipv6


def _tls12_context(verify) -> ssl.SSLContext:
    """Certificate-verifying TLS context with a TLS 1.2 minimum."""
    ctx = ssl.create_default_context()
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.check_hostname = True
    ctx.verify_mode = ssl.CERT_REQUIRED
    ca_path = verify if isinstance(verify, str) else certifi.where()
    if os.path.isdir(ca_path):
        ctx.load_verify_locations(capath=ca_path)
    else:
        ctx.load_verify_locations(cafile=ca_path)
    return ctx


class _PinnedHTTPAdapter(requests.adapters.HTTPAdapter):
    """Connects directly to a pre-validated IP with TLS 1.2+ SNI & cert verification."""

    def __init__(self, pinned_ip: str, orig_host: str, **kwargs) -> None:
        self._pinned_ip = pinned_ip
        self._orig_host = orig_host
        super().__init__(**kwargs)

    def get_connection_with_tls_context(
        self, request, verify, proxies=None, cert=None
    ):
        host_params, pool_kwargs = self.build_connection_pool_key_attributes(
            request, verify, cert
        )
        host_params["host"] = self._pinned_ip
        if host_params.get("scheme") == "https":
            pool_kwargs["server_hostname"] = self._orig_host
            pool_kwargs["assert_hostname"] = self._orig_host
            pool_kwargs["ssl_minimum_version"] = ssl.TLSVersion.TLSv1_2
            # An explicit context makes the TLS 1.2 floor hold even when requests
            # would otherwise hand urllib3 its own preloaded default context.
            pool_kwargs["ssl_context"] = _tls12_context(verify)
        return self.poolmanager.connection_from_host(
            **host_params, pool_kwargs=pool_kwargs
        )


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
    allowed_ports: Iterable[int] | None = DEFAULT_ALLOWED_PORTS,
    user_agent: str = "Mozilla/5.0 (compatible; web2wap/0.1)",
    accept: str = "text/html,application/xhtml+xml,text/plain;q=0.9,*/*;q=0.5",
    session: requests.Session | None = None,
    resolver: Callable[..., list] | None = None,
) -> FetchResult:
    """Fetch a URL safely with DNS pinning, port allowlist, TLS 1.2+, and deadlines."""
    effective_ports = None if allow_private else allowed_ports
    url = normalize_url(raw_url, allowed_ports=effective_ports)
    total_deadline = time.monotonic() + max(timeout * 2, 15)
    headers = {
        "User-Agent": user_agent,
        "Accept": accept,
        "Accept-Language": "en-GB,en;q=0.9",
    }

    for _ in range(max_redirects + 1):
        remaining = total_deadline - time.monotonic()
        if remaining <= 0:
            raise FetchError("Timed out waiting for remote site.")

        parsed = urllib.parse.urlsplit(url)
        orig_host = parsed.hostname or ""
        ips = check_host_allowed(
            orig_host,
            allow_private=allow_private,
            resolver=resolver,
        )

        owns_session = session is None
        if owns_session:
            sess = requests.Session()
            sess.trust_env = False
            adapter = _PinnedHTTPAdapter(pinned_ip=ips[0], orig_host=orig_host)
            sess.mount("http://", adapter)
            sess.mount("https://", adapter)
        else:
            sess = session

        req_timeout = min(float(timeout), max(0.5, remaining))
        req_headers = dict(headers)
        req_headers["Host"] = parsed.netloc
        resp = None
        try:
            try:
                resp = sess.get(
                    url,
                    headers=req_headers,
                    timeout=req_timeout,
                    allow_redirects=False,
                    stream=True,
                )
            except requests.RequestException as exc:
                raise FetchError(f"Connection failed: {exc.__class__.__name__}") from exc

            if resp.status_code in {301, 302, 303, 307, 308}:
                loc = resp.headers.get("Location", "").strip()
                if not loc:
                    raise FetchError("Redirect missing Location header.")
                url = normalize_url(
                    urllib.parse.urljoin(url, loc),
                    allowed_ports=effective_ports,
                )
                continue

            if resp.status_code >= 400:
                raise FetchError(f"Remote site returned HTTP {resp.status_code}.")

            clen = resp.headers.get("Content-Length", "").strip()
            if clen.isdigit() and int(clen) > max_bytes:
                raise FetchError("Remote page is too large.")

            chunks: list[bytes] = []
            total = 0
            try:
                for chunk in resp.iter_content(chunk_size=16384):
                    if time.monotonic() > total_deadline:
                        raise FetchError("Timed out reading remote site.")
                    if not chunk:
                        continue
                    total += len(chunk)
                    if total > max_bytes:
                        raise FetchError("Remote page is too large.")
                    chunks.append(chunk)
            except requests.RequestException as exc:
                raise FetchError(f"Read failed: {exc.__class__.__name__}") from exc

            ctype = resp.headers.get("Content-Type", "application/octet-stream")
            encoding = _extract_charset(ctype)
            return FetchResult(
                url=url,
                status=resp.status_code,
                content_type=ctype.split(";", 1)[0].strip().lower(),
                body=b"".join(chunks),
                encoding=encoding,
            )
        finally:
            if resp is not None:
                resp.close()
            if owns_session:
                sess.close()

    raise FetchError("Too many redirects.")
