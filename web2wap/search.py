"""Lightweight web search: DuckDuckGo HTML with a Bing HTML fallback."""

from __future__ import annotations

import base64
import binascii
import ipaddress
import urllib.parse
from dataclasses import dataclass
from typing import Callable

from bs4 import BeautifulSoup

from .convert import clean_text
from .security import FetchError, FetchResult, is_public_ip, normalize_url, safe_fetch

DDG_HTML_URL = "https://html.duckduckgo.com/html/"
BING_HTML_URL = "https://www.bing.com/search"
DEFAULT_ENGINES = ("duckduckgo", "bing")
BLOCKED_MSG = "Search engine asked for a check. Try typing a direct URL."


class SearchBlocked(FetchError):
    """Raised when a search engine answers with a bot check instead of results."""


@dataclass(frozen=True)
class SearchResult:
    title: str
    url: str
    snippet: str


def _unwrap_ddg_url(href: str, allow_private: bool = False) -> str | None:
    """Extract and validate the real destination URL from a DuckDuckGo link."""
    parsed = urllib.parse.urlsplit(href)
    candidate = href
    if parsed.path.startswith("/l/"):
        qs = urllib.parse.parse_qs(parsed.query)
        target = qs.get("uddg", [""])[0]
        if target:
            candidate = target
    elif href.startswith("//"):
        candidate = "https:" + href

    return _validate_result_url(candidate, allow_private=allow_private)


def _validate_result_url(candidate: str, allow_private: bool = False) -> str | None:
    """Return a clean public http(s) URL, or None if it is unsafe or invalid."""
    if not candidate.lower().startswith(("http://", "https://")):
        return None
    try:
        clean = normalize_url(candidate)
    except FetchError:
        return None

    host = (urllib.parse.urlsplit(clean).hostname or "").lower()
    if not allow_private:
        if host in {"localhost", "localhost.localdomain"}:
            return None
        try:
            ipaddress.ip_address(host)
        except ValueError:
            pass
        else:
            if not is_public_ip(host):
                return None
    return clean


def parse_ddg_html(
    html_bytes: bytes,
    limit: int = 10,
    allow_private: bool = False,
) -> list[SearchResult]:
    """Parse DuckDuckGo HTML search results."""
    soup = BeautifulSoup(html_bytes.decode("utf-8", errors="replace"), "lxml")
    results: list[SearchResult] = []
    for box in soup.select(".result, .web-result"):
        classes = set(box.get("class") or [])
        if "result--ad" in classes:
            continue
        link = box.select_one("a.result__a")
        if not link:
            continue
        href = _unwrap_ddg_url(
            str(link.get("href", "")).strip(), allow_private=allow_private
        )
        if not href:
            continue
        title = clean_text(link.get_text(" ", strip=True))[:90]
        if not title:
            continue
        snip_el = box.select_one(".result__snippet")
        snippet = clean_text(snip_el.get_text(" ", strip=True))[:160] if snip_el else ""
        results.append(SearchResult(title=title, url=href, snippet=snippet))
        if len(results) >= limit:
            break
    return results


def _unwrap_bing_url(href: str, allow_private: bool = False) -> str | None:
    """Extract the real destination from a Bing /ck/a?...&u=a1<base64url> link."""
    parsed = urllib.parse.urlsplit(href)
    candidate = href
    if parsed.netloc.endswith("bing.com") and parsed.path.startswith("/ck/"):
        u = urllib.parse.parse_qs(parsed.query).get("u", [""])[0]
        if not u.startswith("a1"):
            return None
        b64 = u[2:]
        try:
            candidate = base64.urlsafe_b64decode(b64 + "=" * (-len(b64) % 4)).decode(
                "utf-8"
            )
        except (binascii.Error, ValueError, UnicodeDecodeError):
            return None
        candidate = _strip_tracking(candidate)
    return _validate_result_url(candidate, allow_private=allow_private)


def _strip_tracking(url: str) -> str:
    """Drop Bing's per-click msockid tracking parameter."""
    parts = urllib.parse.urlsplit(url)
    if "msockid=" not in parts.query:
        return url
    kept = [
        (k, v)
        for k, v in urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
        if k != "msockid"
    ]
    return urllib.parse.urlunsplit(parts._replace(query=urllib.parse.urlencode(kept)))


def parse_bing_html(
    html_bytes: bytes,
    limit: int = 10,
    allow_private: bool = False,
) -> list[SearchResult]:
    """Parse Bing HTML search results (organic results only, ads skipped)."""
    soup = BeautifulSoup(html_bytes.decode("utf-8", errors="replace"), "lxml")
    results: list[SearchResult] = []
    for box in soup.select("li.b_algo"):
        link = box.select_one("h2 a")
        if not link:
            continue
        href = _unwrap_bing_url(
            str(link.get("href", "")).strip(), allow_private=allow_private
        )
        if not href:
            continue
        title = clean_text(link.get_text(" ", strip=True))[:90]
        if not title:
            continue
        snip_el = box.select_one(".b_caption p") or box.select_one("p")
        snippet = clean_text(snip_el.get_text(" ", strip=True))[:160] if snip_el else ""
        results.append(SearchResult(title=title, url=href, snippet=snippet))
        if len(results) >= limit:
            break
    return results


def _looks_blocked(body: bytes) -> bool:
    low = body.lower()
    return b"anomaly" in low or b"captcha" in low


def _search_one(
    engine: str,
    q: str,
    *,
    limit: int,
    timeout: int,
    max_redirects: int,
    user_agent: str,
    allow_private: bool,
    fetch: Callable[..., FetchResult],
) -> list[SearchResult]:
    if engine == "duckduckgo":
        url = f"{DDG_HTML_URL}?{urllib.parse.urlencode({'q': q})}"
        parser = parse_ddg_html
        max_bytes = 512 * 1024
    elif engine == "bing":
        url = f"{BING_HTML_URL}?{urllib.parse.urlencode({'q': q, 'setlang': 'en-GB'})}"
        parser = parse_bing_html
        max_bytes = 2 * 1024 * 1024  # Bing pages vary from ~120 KB to ~700 KB
    else:
        raise FetchError(f"Unknown search engine: {engine}")
    res = fetch(
        url,
        timeout=timeout,
        max_bytes=max_bytes,
        max_redirects=max_redirects,
        allow_private=allow_private,
        user_agent=user_agent,
    )
    results = parser(res.body, limit=limit, allow_private=allow_private)
    if not results and _looks_blocked(res.body):
        raise SearchBlocked(BLOCKED_MSG)
    return results


def search_web(
    query: str,
    *,
    limit: int = 10,
    timeout: int = 10,
    max_redirects: int = 5,
    user_agent: str = "Mozilla/5.0 (compatible; web2wap/0.1)",
    allow_private: bool = False,
    fetcher: Callable[..., FetchResult] | None = None,
    engines: tuple[str, ...] = DEFAULT_ENGINES,
) -> list[SearchResult]:
    """Run a lightweight web search, trying each engine in order until one works."""
    q = query.strip()
    if not q:
        return []
    fetch = fetcher or safe_fetch
    last_error: FetchError | None = None
    for engine in engines or DEFAULT_ENGINES:
        try:
            results = _search_one(
                engine,
                q,
                limit=limit,
                timeout=timeout,
                max_redirects=max_redirects,
                user_agent=user_agent,
                allow_private=allow_private,
                fetch=fetch,
            )
        except FetchError as exc:
            last_error = exc
            continue
        if results:
            return results
        last_error = None  # engine worked but found nothing
    if last_error is not None:
        raise last_error
    return []
