"""WSGI web application for web2wap."""

from __future__ import annotations

import json
import urllib.parse
from typing import Callable, Iterable

from . import __version__
from .cache import TokenStore, TTLCache
from .config import Config
from .convert import Document, convert_html, convert_plaintext, paginate_blocks
from .images import ImageError, transcode_image
from .render import (
    content_type_for,
    detect_markup,
    render_document,
    render_error,
    render_home,
    render_search_results,
)
from .search import SearchResult, search_web
from .security import FetchError, FetchResult, looks_like_url, normalize_url, safe_fetch

StartResponse = Callable[[str, list[tuple[str, str]]], object]


class Web2WapApp:
    """Lightweight WSGI app that converts modern websites for WAP 1.x/2.0 phones."""

    def __init__(
        self,
        config: Config | None = None,
        fetcher: Callable[..., FetchResult] | None = None,
    ) -> None:
        self.config = config or Config.from_env()
        self._fetcher = fetcher or safe_fetch
        # Keyed by full normalized URL + mode + img flag (collision-proof)
        self.docs = TTLCache(
            max_size=self.config.cache_max_docs,
            ttl=self.config.cache_ttl,
        )
        self.search_cache = TTLCache(max_size=64, ttl=120)
        self.doc_urls = TokenStore(max_size=self.config.cache_max_links)
        self.links = TokenStore(max_size=self.config.cache_max_links)
        self.img_tokens = TokenStore(max_size=self.config.cache_max_links)
        self.img_cache = TTLCache(max_size=64, ttl=self.config.cache_ttl)

    def _read_params(self, environ: dict) -> dict[str, str]:
        qs = urllib.parse.parse_qs(
            environ.get("QUERY_STRING", ""), keep_blank_values=False
        )
        params = {k: v[0] for k, v in qs.items() if v}
        if environ.get("REQUEST_METHOD", "GET").upper() == "POST":
            try:
                length = int(environ.get("CONTENT_LENGTH") or 0)
            except ValueError:
                length = 0
            if 0 < length <= 16384:
                raw = environ["wsgi.input"].read(length).decode("utf-8", errors="replace")
                for k, v in urllib.parse.parse_qs(raw, keep_blank_values=False).items():
                    if v and k not in params:
                        params[k] = v[0]
        return params

    def _response(
        self,
        start_response: StartResponse,
        body: bytes,
        content_type: str,
        status: str = "200 OK",
    ) -> Iterable[bytes]:
        headers = [
            ("Content-Type", content_type),
            ("Content-Length", str(len(body))),
            ("Cache-Control", "no-cache"),
            ("X-Content-Type-Options", "nosniff"),
            ("X-Frame-Options", "DENY"),
            ("Referrer-Policy", "no-referrer"),
            (
                "Content-Security-Policy",
                "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; form-action 'self'",
            ),
        ]
        start_response(status, headers)
        return [body]

    def _fetch_and_convert(
        self,
        raw_url: str,
        *,
        mode: str,
        include_images: bool,
    ) -> tuple[str, Document]:
        norm = normalize_url(raw_url)
        cache_key = f"{norm}\x00{mode}\x00{int(include_images)}"
        cached = self.docs.get(cache_key)
        if cached is not None:
            return cached  # (final_doc_id, Document)

        res = self._fetcher(
            norm,
            timeout=self.config.timeout,
            max_bytes=self.config.max_bytes,
            max_redirects=self.config.max_redirects,
            allow_private=self.config.allow_private_ips,
            user_agent=self.config.user_agent,
        )
        final_id = self.doc_urls.shorten(res.url)
        self.links.shorten(res.url)

        if res.content_type in {"text/html", "application/xhtml+xml", "application/xml"}:
            doc = convert_html(
                res.body,
                res.url,
                encoding=res.encoding,
                mode=mode,
                include_images=include_images,
            )
        elif res.content_type.startswith("text/"):
            doc = convert_plaintext(res.body, res.url, encoding=res.encoding)
        else:
            raise FetchError(f"Unsupported content type: {res.content_type}")

        entry = (final_id, doc)
        final_key = f"{res.url}\x00{mode}\x00{int(include_images)}"
        self.docs.set(final_key, entry)
        if final_key != cache_key:
            self.docs.set(cache_key, entry)
        return entry

    def _search_cached(self, query: str) -> list[SearchResult]:
        key = query.strip().lower()
        cached = self.search_cache.get(key)
        if cached is not None:
            return cached
        results = search_web(
            query,
            timeout=self.config.timeout,
            max_redirects=self.config.max_redirects,
            user_agent=self.config.user_agent,
            allow_private=self.config.allow_private_ips,
            fetcher=self._fetcher,
        )
        self.search_cache.set(key, results)
        return results

    def _link_query_suffix(
        self,
        *,
        mode: str,
        show_images: bool,
        forced_fmt: str,
    ) -> str:
        extra: dict[str, str] = {}
        if mode == "full":
            extra["m"] = "full"
        if show_images:
            extra["img"] = "1"
        if forced_fmt:
            extra["fmt"] = forced_fmt
        return ("?" + urllib.parse.urlencode(extra)) if extra else ""

    def _make_link_builder(
        self,
        *,
        mode: str,
        show_images: bool,
        forced_fmt: str,
    ) -> Callable[[str], str]:
        suffix = self._link_query_suffix(
            mode=mode, show_images=show_images, forced_fmt=forced_fmt
        )

        def build(target_url: str) -> str:
            tok = self.links.shorten(target_url)
            return f"/l/{tok}{suffix}"

        return build

    def _make_img_builder(self) -> Callable[[str, str], str]:
        def build(src_url: str, fmt: str) -> str:
            tok = self.img_tokens.shorten(src_url)
            return f"/img?t={tok}&f={fmt}"

        return build

    def _render_page_response(
        self,
        start_response: StartResponse,
        *,
        url: str,
        accept: str,
        markup: str,
        forced_fmt: str,
        mode: str,
        show_images: bool,
        page: int,
    ) -> Iterable[bytes]:
        doc_id, doc = self._fetch_and_convert(
            url, mode=mode, include_images=show_images
        )
        suffix = self._link_query_suffix(
            mode=mode, show_images=show_images, forced_fmt=forced_fmt
        )
        # Account for real XML-escaped link tag overhead: <a href="/l/12345678..."></a>
        escaped_suffix_len = len(suffix.replace("&", "&amp;"))
        link_overhead = 28 + escaped_suffix_len
        max_bytes = (
            self.config.wml_chunk_chars
            if markup == "wml"
            else self.config.html_chunk_chars
        )
        chunk, cur_page, total_pages = paginate_blocks(
            doc.blocks, page, max_bytes, link_overhead=link_overhead
        )
        body = render_document(
            markup,
            doc,
            doc_id,
            chunk,
            page=cur_page,
            total_pages=total_pages,
            show_images=show_images,
            site_title=self.config.site_title,
            forced_fmt=forced_fmt,
            link_url=self._make_link_builder(
                mode=mode, show_images=show_images, forced_fmt=forced_fmt
            ),
            img_url=self._make_img_builder(),
        )
        return self._response(
            start_response,
            body.encode("utf-8"),
            content_type_for(markup, accept),
        )

    def __call__(
        self, environ: dict, start_response: StartResponse
    ) -> Iterable[bytes]:
        path = environ.get("PATH_INFO", "/") or "/"
        params = self._read_params(environ)
        accept = environ.get("HTTP_ACCEPT", "")
        forced_fmt = params.get("fmt", "").strip().lower()
        if forced_fmt not in {"wml", "xhtml", "html"}:
            forced_fmt = ""
        markup = detect_markup(accept, forced_fmt)
        mode = "full" if params.get("m") == "full" else "reader"
        show_images = params.get("img") == "1"
        try:
            page = max(1, int(params.get("p", "1")))
        except ValueError:
            page = 1

        try:
            if path == "/health":
                payload = json.dumps(
                    {"ok": True, "app": "web2wap", "version": __version__}
                ).encode("utf-8")
                return self._response(start_response, payload, "application/json")

            if path == "/":
                body = render_home(
                    markup,
                    site_title=self.config.site_title,
                    forced_fmt=forced_fmt,
                    link_url=self._make_link_builder(
                        mode="reader", show_images=False, forced_fmt=forced_fmt
                    ),
                )
                return self._response(
                    start_response,
                    body.encode("utf-8"),
                    content_type_for(markup, accept),
                )

            if path == "/go":
                raw = (params.get("u") or params.get("q") or "").strip()
                if not raw:
                    raise FetchError("Type a website address or search words.")
                if params.get("u") or looks_like_url(raw):
                    return self._render_page_response(
                        start_response,
                        url=raw,
                        accept=accept,
                        markup=markup,
                        forced_fmt=forced_fmt,
                        mode=mode,
                        show_images=show_images,
                        page=page,
                    )
                results = self._search_cached(raw)
                body = render_search_results(
                    markup,
                    raw,
                    results,
                    site_title=self.config.site_title,
                    forced_fmt=forced_fmt,
                    link_url=self._make_link_builder(
                        mode=mode, show_images=show_images, forced_fmt=forced_fmt
                    ),
                    page=page,
                    per_page=4 if markup == "wml" else 8,
                )
                return self._response(
                    start_response,
                    body.encode("utf-8"),
                    content_type_for(markup, accept),
                )

            if path == "/s":
                query = params.get("q", "").strip()
                if not query:
                    raise FetchError("Type search words first.")
                results = self._search_cached(query)
                body = render_search_results(
                    markup,
                    query,
                    results,
                    site_title=self.config.site_title,
                    forced_fmt=forced_fmt,
                    link_url=self._make_link_builder(
                        mode=mode, show_images=show_images, forced_fmt=forced_fmt
                    ),
                    page=page,
                    per_page=4 if markup == "wml" else 8,
                )
                return self._response(
                    start_response,
                    body.encode("utf-8"),
                    content_type_for(markup, accept),
                )

            if path.startswith("/l/"):
                token = path[3:].strip("/")
                target = self.links.resolve(token)
                if not target:
                    raise FetchError("Link expired. Go back to Home and open it again.")
                return self._render_page_response(
                    start_response,
                    url=target,
                    accept=accept,
                    markup=markup,
                    forced_fmt=forced_fmt,
                    mode=mode,
                    show_images=show_images,
                    page=page,
                )

            if path.startswith("/p/"):
                doc_id = path[3:].strip("/")
                target = self.doc_urls.resolve(doc_id)
                if not target:
                    raise FetchError("Page expired. Go back to Home and open it again.")
                return self._render_page_response(
                    start_response,
                    url=target,
                    accept=accept,
                    markup=markup,
                    forced_fmt=forced_fmt,
                    mode=mode,
                    show_images=show_images,
                    page=page,
                )

            if path == "/img":
                tok = params.get("t", "").strip()
                raw_fmt = params.get("f", "jpg").strip().lower()
                fmt = raw_fmt if raw_fmt in {"jpg", "gif", "wbmp"} else "jpg"
                src = self.img_tokens.resolve(tok)
                if not src:
                    return self._response(
                        start_response, b"Image expired", "text/plain", "404 Not Found"
                    )
                ikey = f"{tok}:{fmt}"
                cached_img = self.img_cache.get(ikey)
                if cached_img is not None:
                    data, ctype = cached_img
                    return self._response(start_response, data, ctype)
                try:
                    res = self._fetcher(
                        src,
                        timeout=self.config.timeout,
                        max_bytes=self.config.max_bytes,
                        max_redirects=self.config.max_redirects,
                        allow_private=self.config.allow_private_ips,
                        user_agent=self.config.user_agent,
                        accept="image/*",
                    )
                    if not res.content_type.startswith("image/"):
                        raise ImageError("Remote resource is not an image.")
                    data, ctype = transcode_image(
                        res.body,
                        fmt=fmt,
                        max_width=self.config.img_max_width,
                        max_height=self.config.img_max_height,
                    )
                except FetchError as exc:
                    return self._response(
                        start_response,
                        str(exc).encode("utf-8"),
                        "text/plain; charset=utf-8",
                        "502 Bad Gateway",
                    )
                except ImageError as exc:
                    return self._response(
                        start_response,
                        str(exc).encode("utf-8"),
                        "text/plain; charset=utf-8",
                        "415 Unsupported Media Type",
                    )
                self.img_cache.set(ikey, (data, ctype))
                return self._response(start_response, data, ctype)

            body = render_error(
                markup,
                "Page not found.",
                site_title=self.config.site_title,
                forced_fmt=forced_fmt,
            )
            return self._response(
                start_response,
                body.encode("utf-8"),
                content_type_for(markup, accept),
                "404 Not Found",
            )
        except (FetchError, ImageError) as exc:
            body = render_error(
                markup,
                str(exc),
                site_title=self.config.site_title,
                forced_fmt=forced_fmt,
            )
            return self._response(
                start_response,
                body.encode("utf-8"),
                content_type_for(markup, accept),
                "200 OK",  # WAP 1.x browsers often hide custom error text on 4xx/5xx
            )


def create_app(config: Config | None = None) -> Web2WapApp:
    return Web2WapApp(config=config)
