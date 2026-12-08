"""Runtime configuration loaded from environment variables."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass

_SAFE_BASE_PATH_RE = re.compile(r"^/[a-zA-Z0-9_-]+(?:/[a-zA-Z0-9_-]+)*$")


def sanitize_base_path(raw: str) -> str:
    """Normalize an optional URL subpath prefix like '/web' (or '' for root)."""
    s = (raw or "").strip()
    if not s or s == "/":
        return ""
    if not s.startswith("/"):
        s = "/" + s
    s = s.rstrip("/")
    if _SAFE_BASE_PATH_RE.match(s):
        return s
    return ""


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name, "").strip().lower()
    if not raw:
        return default
    return raw in {"1", "true", "yes", "on"}


def _env_ports(name: str, default: tuple[int, ...]) -> tuple[int, ...]:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    ports: list[int] = []
    for item in raw.split(","):
        item = item.strip()
        if not item:
            continue
        try:
            p = int(item)
        except ValueError:
            continue
        if 1 <= p <= 65535 and p not in ports:
            ports.append(p)
    return tuple(ports) if ports else default


_KNOWN_ENGINES = ("duckduckgo", "bing")


def _env_engines(name: str, default: tuple[str, ...]) -> tuple[str, ...]:
    raw = os.environ.get(name, "").strip().lower()
    if not raw:
        return default
    engines: list[str] = []
    for item in raw.split(","):
        item = item.strip()
        if item in _KNOWN_ENGINES and item not in engines:
            engines.append(item)
    return tuple(engines) if engines else default


@dataclass(frozen=True)
class Config:
    host: str = "0.0.0.0"
    port: int = 8080
    site_title: str = "web2wap"
    timeout: int = 10
    max_bytes: int = 2 * 1024 * 1024
    max_redirects: int = 5
    wml_chunk_chars: int = 680
    html_chunk_chars: int = 4000
    img_max_width: int = 120
    img_max_height: int = 120
    cache_ttl: int = 300
    cache_max_docs: int = 128
    cache_max_links: int = 4096
    allow_private_ips: bool = False
    allowed_ports: tuple[int, ...] = (80, 443)
    rate_limit_per_min: int = 60
    trust_proxy_headers: bool = False
    base_path: str = ""
    search_engines: tuple[str, ...] = _KNOWN_ENGINES
    user_agent: str = (
        "Mozilla/5.0 (compatible; web2wap/0.1; +https://github.com/GymPartners/web2wap)"
    )

    @classmethod
    def from_env(cls) -> "Config":
        return cls(
            host=os.environ.get("WEB2WAP_HOST", cls.host),
            port=_env_int("WEB2WAP_PORT", cls.port),
            site_title=os.environ.get("WEB2WAP_TITLE", cls.site_title),
            timeout=_env_int("WEB2WAP_TIMEOUT", cls.timeout),
            max_bytes=_env_int("WEB2WAP_MAX_BYTES", cls.max_bytes),
            max_redirects=_env_int("WEB2WAP_MAX_REDIRECTS", cls.max_redirects),
            wml_chunk_chars=_env_int("WEB2WAP_WML_CHUNK", cls.wml_chunk_chars),
            html_chunk_chars=_env_int("WEB2WAP_HTML_CHUNK", cls.html_chunk_chars),
            img_max_width=_env_int("WEB2WAP_IMG_MAX_WIDTH", cls.img_max_width),
            img_max_height=_env_int("WEB2WAP_IMG_MAX_HEIGHT", cls.img_max_height),
            cache_ttl=_env_int("WEB2WAP_CACHE_TTL", cls.cache_ttl),
            cache_max_docs=_env_int("WEB2WAP_CACHE_MAX_DOCS", cls.cache_max_docs),
            cache_max_links=_env_int("WEB2WAP_CACHE_MAX_LINKS", cls.cache_max_links),
            allow_private_ips=_env_bool("WEB2WAP_ALLOW_PRIVATE", cls.allow_private_ips),
            allowed_ports=_env_ports("WEB2WAP_ALLOWED_PORTS", cls.allowed_ports),
            rate_limit_per_min=_env_int("WEB2WAP_RATE_LIMIT", cls.rate_limit_per_min),
            trust_proxy_headers=_env_bool(
                "WEB2WAP_TRUST_PROXY", cls.trust_proxy_headers
            ),
            base_path=sanitize_base_path(os.environ.get("WEB2WAP_BASE_PATH", cls.base_path)),
            search_engines=_env_engines("WEB2WAP_SEARCH_ENGINES", cls.search_engines),
            user_agent=os.environ.get("WEB2WAP_USER_AGENT", cls.user_agent),
        )
