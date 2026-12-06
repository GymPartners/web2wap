"""Runtime configuration loaded from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass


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
            user_agent=os.environ.get("WEB2WAP_USER_AGENT", cls.user_agent),
        )
