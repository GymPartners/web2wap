"""Lightweight web search backed by DuckDuckGo HTML lite."""

from __future__ import annotations

import ipaddress
import urllib.parse
from dataclasses import dataclass
from typing import Callable

from bs4 import BeautifulSoup

from .convert import clean_text
from .security import FetchError, FetchResult, is_public_ip, normalize_url, safe_fetch

DDG_HTML_URL = "https://html.duckduckgo.com/html/"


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


def search_web(
    query: str,
    *,
    limit: int = 10,
    timeout: int = 10,
    max_redirects: int = 5,
    user_agent: str = "Mozilla/5.0 (compatible; web2wap/0.1)",
    allow_private: bool = False,
    fetcher: Callable[..., FetchResult] | None = None,
) -> list[SearchResult]:
    """Run a lightweight web search and return clean results."""
    q = query.strip()
    if not q:
        return []
    url = f"{DDG_HTML_URL}?{urllib.parse.urlencode({'q': q})}"
    fetch = fetcher or safe_fetch
    res = fetch(
        url,
        timeout=timeout,
        max_bytes=512 * 1024,
        max_redirects=max_redirects,
        allow_private=allow_private,
        user_agent=user_agent,
    )
    results = parse_ddg_html(res.body, limit=limit, allow_private=allow_private)
    if not results and b"anomaly" in res.body.lower():
        raise FetchError("Search engine asked for a check. Try typing a direct URL.")
    return results
