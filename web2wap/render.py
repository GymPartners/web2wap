"""Renderers for WML 1.1 (WAP 1.x), XHTML-MP 1.0 (WAP 2.0), and lite HTML."""

from __future__ import annotations

import urllib.parse
from html import escape as _html_escape
from typing import Callable

from .convert import (
    Block,
    Document,
    Heading,
    ImageBlock,
    LinkRun,
    ListItem,
    Paragraph,
    Rule,
    Run,
    TextRun,
)
from .search import SearchResult

WML_HEAD = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    '<!DOCTYPE wml PUBLIC "-//WAPFORUM//DTD WML 1.1//EN" '
    '"http://www.wapforum.org/DTD/wml_1.1.xml">\n'
)

XHTML_HEAD = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    '<!DOCTYPE html PUBLIC "-//WAPFORUM//DTD XHTML Mobile 1.0//EN" '
    '"http://www.wapforum.org/DTD/xhtml-mobile10.dtd">\n'
    '<html xmlns="http://www.w3.org/1999/xhtml">\n'
)

HTML_HEAD = "<!DOCTYPE html>\n<html>\n"

LITE_CSS = (
    "body{margin:0;padding:0;background:#f4f4ef;color:#111;font-family:sans-serif;font-size:small}"
    ".hd{background:#124191;color:#fff;padding:4px 6px;font-weight:bold;border-bottom:2px solid #0b2654}"
    ".hd a{color:#fff;text-decoration:none}"
    ".bar{background:#e4e8f0;padding:3px 6px;border-bottom:1px solid #b8c2d4;font-size:x-small}"
    ".wrap{padding:6px}"
    "p{margin:0 0 6px 0}"
    "h1,h2,h3{margin:6px 0 4px 0;font-size:medium;color:#124191}"
    "ul{margin:4px 0 6px 16px;padding:0}"
    "li{margin:0 0 3px 0}"
    "a{color:#124191}"
    "img{border:0;max-width:100%}"
    ".nav{background:#e4e8f0;padding:4px 6px;border-top:1px solid #b8c2d4;font-size:x-small}"
    ".ft{background:#124191;color:#d9e2f3;padding:4px 6px;font-size:x-small;text-align:center}"
    ".ft a{color:#9bbc0f}"
    ".err{background:#fde8e8;border:1px solid #c53030;color:#742a2a;padding:6px;margin:4px 0}"
    "input[type=text]{width:92%;max-width:340px}"
)

DESKTOP_CSS = (
    "html{background:#e8eaef}"
    "body{max-width:520px;margin:12px auto;border:2px solid #111;background:#f4f4ef;"
    "font-size:15px;line-height:1.45}"
    ".hd{padding:8px 10px;font-size:16px}"
    ".bar,.nav,.ft{font-size:12px;padding:6px 10px}"
    ".wrap{padding:10px}"
)

BOOKMARKS = [
    ("Wikipedia", "https://en.wikipedia.org/wiki/Main_Page"),
    ("BBC News", "https://www.bbc.co.uk/news"),
    ("Hacker News", "https://news.ycombinator.com/"),
    ("NPR Text", "https://text.npr.org/"),
    ("CNN Lite", "https://lite.cnn.com/"),
]


def detect_markup(accept: str, forced: str = "") -> str:
    """Choose 'wml', 'xhtml', or 'html' from override or HTTP Accept header."""
    f = forced.strip().lower()
    if f in {"wml", "xhtml", "html"}:
        return f
    acc = (accept or "").lower()
    if "application/vnd.wap.xhtml+xml" in acc:
        return "xhtml"
    if "text/html" in acc:
        return "html"
    if "application/xhtml+xml" in acc:
        return "xhtml"
    if "text/vnd.wap.wml" in acc:
        return "wml"
    return "wml"


def content_type_for(markup: str) -> str:
    return {
        "wml": "text/vnd.wap.wml; charset=utf-8",
        "xhtml": "application/vnd.wap.xhtml+xml; charset=utf-8",
    }.get(markup, "text/html; charset=utf-8")


def wml_esc(text: str) -> str:
    """Escape XML entities AND WML '$' variable sigils."""
    return _html_escape(text, quote=True).replace("$", "$$")


def html_esc(text: str) -> str:
    return _html_escape(text, quote=True)


def _qs(params: dict[str, str | int | None]) -> str:
    clean = {k: str(v) for k, v in params.items() if v not in (None, "")}
    if not clean:
        return ""
    return "?" + urllib.parse.urlencode(clean)


def _host_label(url: str) -> str:
    return urllib.parse.urlsplit(url).hostname or url[:40]


def _render_runs_wml(
    runs: list[Run],
    link_url: Callable[[str], str],
) -> str:
    parts: list[str] = []
    for run in runs:
        if isinstance(run, TextRun):
            parts.append(wml_esc(run.text))
        else:
            href = wml_esc(link_url(run.href))
            parts.append(f'<a href="{href}">{wml_esc(run.text)}</a>')
    return " ".join(parts)


def _render_runs_html(
    runs: list[Run],
    link_url: Callable[[str], str],
) -> str:
    parts: list[str] = []
    for run in runs:
        if isinstance(run, TextRun):
            parts.append(html_esc(run.text))
        else:
            href = html_esc(link_url(run.href))
            parts.append(f'<a href="{href}">{html_esc(run.text)}</a>')
    return " ".join(parts)


def _wrap_html(
    markup: str,
    title: str,
    site_title: str,
    body_html: str,
    *,
    bar_html: str = "",
    nav_html: str = "",
    forced_fmt: str = "",
    home_href: str = "/",
    switch_base: str = "/",
    switch_params: dict[str, str | int | None] | None = None,
) -> str:
    head = XHTML_HEAD if markup == "xhtml" else HTML_HEAD
    css = LITE_CSS if markup == "xhtml" else (LITE_CSS + DESKTOP_CSS)
    meta_vp = (
        '<meta name="viewport" content="width=device-width,initial-scale=1"/>\n'
        if markup == "html"
        else ""
    )
    sp = dict(switch_params or {})
    fmt_links = []
    for code, label in (("wml", "WML"), ("xhtml", "XHTML"), ("html", "HTML")):
        p = dict(sp)
        p["fmt"] = code
        href = html_esc(switch_base + _qs(p))
        if code == markup:
            fmt_links.append(f"<b>{label}</b>")
        else:
            fmt_links.append(f'<a href="{href}">{label}</a>')
    bar = f'<div class="bar">{bar_html}</div>' if bar_html else ""
    nav = f'<div class="nav">{nav_html}</div>' if nav_html else ""
    return (
        f"{head}"
        f"<head>\n"
        f"<title>{html_esc(title)}</title>\n"
        f"{meta_vp}"
        f'<style type="text/css">{css}</style>\n'
        f"</head>\n"
        f"<body>\n"
        f'<div class="hd"><a href="{html_esc(home_href)}">{html_esc(site_title)}</a></div>\n'
        f"{bar}\n"
        f'<div class="wrap">{body_html}</div>\n'
        f"{nav}\n"
        f'<div class="ft">View: {" | ".join(fmt_links)}</div>\n'
        f"</body>\n</html>\n"
    )


def render_home(
    markup: str,
    *,
    site_title: str,
    forced_fmt: str,
    link_url: Callable[[str], str],
) -> str:
    """Render the homepage with URL/search input and quick links."""
    if markup == "wml":
        fmt_field = (
            f'<postfield name="fmt" value="{wml_esc(forced_fmt)}"/>'
            if forced_fmt
            else ""
        )
        bm_lines = "<br/>\n".join(
            f'<a href="{wml_esc(link_url(u))}">{wml_esc(name)}</a>'
            for name, u in BOOKMARKS
        )
        return (
            f"{WML_HEAD}"
            f"<wml>\n"
            f'<card id="home" title="{wml_esc(site_title[:24])}">\n'
            f"<p><b>{wml_esc(site_title)}</b><br/>\n"
            f"URL or search:<br/>\n"
            f'<input name="q" emptyok="false"/><br/>\n'
            f'<anchor>Go<go href="/go" method="get">'
            f'<postfield name="q" value="$(q)"/>{fmt_field}'
            f"</go></anchor></p>\n"
            f"<p><b>Quick links</b><br/>\n{bm_lines}</p>\n"
            f"</card>\n</wml>\n"
        )

    hidden_fmt = (
        f'<input type="hidden" name="fmt" value="{html_esc(forced_fmt)}"/>'
        if forced_fmt
        else ""
    )
    bm_items = "".join(
        f'<li><a href="{html_esc(link_url(u))}">{html_esc(name)}</a></li>'
        for name, u in BOOKMARKS
    )
    body = (
        "<p>Type a website address or search words:</p>"
        '<form action="/go" method="get">'
        f"{hidden_fmt}"
        '<p><input type="text" name="q" value=""/> '
        '<input type="submit" value="Go"/></p>'
        "<p>Mode: "
        '<select name="m">'
        '<option value="reader">Reader (clean)</option>'
        '<option value="full">Full (all links)</option>'
        "</select> "
        '<select name="img">'
        '<option value="0">Text only</option>'
        '<option value="1">Small images</option>'
        "</select></p>"
        "</form>"
        f"<h2>Quick links</h2><ul>{bm_items}</ul>"
    )
    return _wrap_html(
        markup,
        site_title,
        site_title,
        body,
        forced_fmt=forced_fmt,
        home_href="/" + _qs({"fmt": forced_fmt}),
        switch_base="/",
    )


def render_error(
    markup: str,
    message: str,
    *,
    site_title: str,
    forced_fmt: str,
) -> str:
    """Render a compact error screen."""
    home_href = "/" + _qs({"fmt": forced_fmt})
    if markup == "wml":
        return (
            f"{WML_HEAD}"
            f"<wml>\n"
            f'<card id="err" title="Error">\n'
            f'<do type="prev" label="Back"><prev/></do>\n'
            f"<p><b>Error</b><br/>{wml_esc(message)}</p>\n"
            f'<p><a href="{wml_esc(home_href)}">Home</a></p>\n'
            f"</card>\n</wml>\n"
        )
    body = (
        f'<div class="err"><b>Error:</b> {html_esc(message)}</div>'
        f'<p><a href="{html_esc(home_href)}">Back to {html_esc(site_title)}</a></p>'
    )
    return _wrap_html(
        markup,
        f"Error - {site_title}",
        site_title,
        body,
        forced_fmt=forced_fmt,
        home_href=home_href,
        switch_base="/",
    )


def render_search_results(
    markup: str,
    query: str,
    results: list[SearchResult],
    *,
    site_title: str,
    forced_fmt: str,
    link_url: Callable[[str], str],
    page: int = 1,
    per_page: int = 5,
) -> str:
    """Render paginated web search results."""
    total_pages = max(1, (len(results) + per_page - 1) // per_page)
    page = max(1, min(page, total_pages))
    start = (page - 1) * per_page
    slice_res = results[start : start + per_page]
    home_href = "/" + _qs({"fmt": forced_fmt})

    def page_href(p: int) -> str:
        return "/s" + _qs({"q": query, "p": p, "fmt": forced_fmt})

    if markup == "wml":
        items: list[str] = []
        if not slice_res:
            items.append("<p>No results found.</p>")
        else:
            for r in slice_res:
                href = wml_esc(link_url(r.url))
                snip = f"<br/>{wml_esc(r.snippet[:90])}" if r.snippet else ""
                items.append(f'<p><a href="{href}">{wml_esc(r.title[:55])}</a>{snip}</p>')
        nav_parts: list[str] = []
        if page > 1:
            nav_parts.append(f'<a href="{wml_esc(page_href(page - 1))}">Prev</a>')
        if page < total_pages:
            nav_parts.append(f'<a href="{wml_esc(page_href(page + 1))}">Next</a>')
        nav_parts.append(f'<a href="{wml_esc(home_href)}">Home</a>')
        return (
            f"{WML_HEAD}"
            f"<wml>\n"
            f'<card id="sr" title="Search {page}/{total_pages}">\n'
            f'<do type="prev" label="Back"><prev/></do>\n'
            f"<p><b>Search:</b> {wml_esc(query[:40])}</p>\n"
            + "\n".join(items)
            + f"\n<p>{' | '.join(nav_parts)}</p>\n"
            f"</card>\n</wml>\n"
        )

    parts: list[str] = [f"<h1>Search: {html_esc(query)}</h1>"]
    if not slice_res:
        parts.append("<p>No results found.</p>")
    else:
        for r in slice_res:
            href = html_esc(link_url(r.url))
            host = html_esc(_host_label(r.url))
            snip = f"<br/>{html_esc(r.snippet)}" if r.snippet else ""
            parts.append(
                f'<p><a href="{href}"><b>{html_esc(r.title)}</b></a> '
                f"({host}){snip}</p>"
            )

    nav_links: list[str] = []
    if page > 1:
        nav_links.append(f'<a href="{html_esc(page_href(page - 1))}">Prev</a>')
    nav_links.append(f"Page {page}/{total_pages}")
    if page < total_pages:
        nav_links.append(f'<a href="{html_esc(page_href(page + 1))}">Next</a>')
    nav_links.append(f'<a href="{html_esc(home_href)}">Home</a>')

    return _wrap_html(
        markup,
        f"Search: {query[:30]} - {site_title}",
        site_title,
        "\n".join(parts),
        nav_html=" | ".join(nav_links),
        forced_fmt=forced_fmt,
        home_href=home_href,
        switch_base="/s",
        switch_params={"q": query, "p": page},
    )


def render_document(
    markup: str,
    doc: Document,
    doc_id: str,
    blocks: list[Block],
    *,
    page: int,
    total_pages: int,
    show_images: bool,
    site_title: str,
    forced_fmt: str,
    link_url: Callable[[str], str],
    img_url: Callable[[str, str], str],
) -> str:
    """Render one paginated slice of a converted website."""
    home_href = "/" + _qs({"fmt": forced_fmt})
    other_mode = "full" if doc.mode == "reader" else "reader"
    other_mode_label = "Full" if doc.mode == "reader" else "Reader"
    img_flag = "1" if show_images else "0"
    toggle_img_flag = "0" if show_images else "1"
    toggle_img_label = "No img" if show_images else "Images"

    def doc_href(
        p: int = page,
        m: str = doc.mode,
        im: str = img_flag,
    ) -> str:
        return f"/p/{doc_id}" + _qs(
            {
                "p": p if p > 1 else None,
                "m": m if m != "reader" else None,
                "img": im if im == "1" else None,
                "fmt": forced_fmt or None,
            }
        )

    if markup == "wml":
        out: list[str] = []
        if page == 1:
            out.append(f"<p><b>{wml_esc(doc.title[:50])}</b></p>")
        if not blocks:
            out.append("<p>(No readable text on this page.)</p>")
        for blk in blocks:
            if isinstance(blk, Heading):
                out.append(f"<p><b>{wml_esc(blk.text[:70])}</b></p>")
            elif isinstance(blk, Paragraph):
                out.append(f"<p>{_render_runs_wml(blk.runs, link_url)}</p>")
            elif isinstance(blk, ListItem):
                out.append(f"<p>* {_render_runs_wml(blk.runs, link_url)}</p>")
            elif isinstance(blk, ImageBlock):
                if show_images:
                    src = wml_esc(img_url(blk.src, "wbmp"))
                    out.append(
                        f'<p><img src="{src}" alt="{wml_esc(blk.alt[:30])}"/></p>'
                    )
            elif isinstance(blk, Rule):
                out.append("<p>---</p>")

        nav: list[str] = []
        if page > 1:
            nav.append(f'<a href="{wml_esc(doc_href(p=page - 1))}">Prev</a>')
        nav.append(f"{page}/{total_pages}")
        if page < total_pages:
            nav.append(f'<a href="{wml_esc(doc_href(p=page + 1))}">Next</a>')
        tools = [
            f'<a href="{wml_esc(doc_href(p=1, m=other_mode))}">{other_mode_label}</a>',
            f'<a href="{wml_esc(home_href)}">Home</a>',
        ]
        card_title = f"{doc.title[:16]} {page}/{total_pages}"
        return (
            f"{WML_HEAD}"
            f"<wml>\n"
            f'<card id="d" title="{wml_esc(card_title)}">\n'
            f'<do type="prev" label="Back"><prev/></do>\n'
            + "\n".join(out)
            + f"\n<p>{' | '.join(nav)}<br/>{' | '.join(tools)}</p>\n"
            f"</card>\n</wml>\n"
        )

    # XHTML-MP / lite HTML
    img_fmt = "gif" if markup == "xhtml" else "jpg"
    body_parts: list[str] = []
    if page == 1:
        body_parts.append(f"<h1>{html_esc(doc.title)}</h1>")
    if not blocks:
        body_parts.append("<p>(No readable text found on this page.)</p>")

    in_list = False
    for blk in blocks:
        if isinstance(blk, ListItem):
            if not in_list:
                body_parts.append("<ul>")
                in_list = True
            body_parts.append(f"<li>{_render_runs_html(blk.runs, link_url)}</li>")
            continue
        if in_list:
            body_parts.append("</ul>")
            in_list = False

        if isinstance(blk, Heading):
            tag = "h2" if blk.level <= 2 else "h3"
            body_parts.append(f"<{tag}>{html_esc(blk.text)}</{tag}>")
        elif isinstance(blk, Paragraph):
            body_parts.append(f"<p>{_render_runs_html(blk.runs, link_url)}</p>")
        elif isinstance(blk, ImageBlock):
            if show_images:
                src = html_esc(img_url(blk.src, img_fmt))
                body_parts.append(
                    f'<p><img src="{src}" alt="{html_esc(blk.alt)}"/></p>'
                )
        elif isinstance(blk, Rule):
            body_parts.append("<hr/>")
    if in_list:
        body_parts.append("</ul>")

    bar = (
        f"<b>{html_esc(_host_label(doc.url))}</b> | "
        f'<a href="{html_esc(doc_href(p=1, m=other_mode))}">{other_mode_label}</a> | '
        f'<a href="{html_esc(doc_href(p=1, im=toggle_img_flag))}">{toggle_img_label}</a>'
    )

    nav_parts: list[str] = []
    if page > 1:
        nav_parts.append(f'<a href="{html_esc(doc_href(p=page - 1))}">Prev</a>')
    nav_parts.append(f"Page {page}/{total_pages}")
    if page < total_pages:
        nav_parts.append(f'<a href="{html_esc(doc_href(p=page + 1))}">Next</a>')
    nav_parts.append(f'<a href="{html_esc(home_href)}">Home</a>')

    return _wrap_html(
        markup,
        f"{doc.title[:40]} - {site_title}",
        site_title,
        "\n".join(body_parts),
        bar_html=bar,
        nav_html=" | ".join(nav_parts),
        forced_fmt=forced_fmt,
        home_href=home_href,
        switch_base=f"/p/{doc_id}",
        switch_params={
            "p": page if page > 1 else None,
            "m": doc.mode if doc.mode != "reader" else None,
            "img": img_flag if img_flag == "1" else None,
        },
    )
