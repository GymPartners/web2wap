"""HTML cleaner, content extractor, structured block builder, and paginator."""

from __future__ import annotations

import re
import urllib.parse
from dataclasses import dataclass, field
from typing import Iterable

from bs4 import BeautifulSoup, Comment, Doctype, NavigableString, ProcessingInstruction, Tag

PUNCT_MAP = str.maketrans(
    {
        "\u2018": "'",
        "\u2019": "'",
        "\u201a": ",",
        "\u201c": '"',
        "\u201d": '"',
        "\u2013": "-",
        "\u2014": " - ",
        "\u2026": "...",
        "\u00a0": " ",
        "\u2022": "*",
        "\u00b7": "*",
        "\u200b": "",
        "\u200c": "",
        "\u200d": "",
        "\ufeff": "",
    }
)

# XML 1.0 illegal characters: control chars, surrogates, and non-characters
ILLEGAL_XML_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ud800-\udfff\ufffe\uffff]")
WS_RE = re.compile(r"\s+")
META_CHARSET_RE = re.compile(
    rb'<meta[^>]+charset=["\']?\s*([a-zA-Z0-9._-]+)', re.I
)

MAX_DOM_DEPTH = 64
MAX_LINKS_PER_PAGE = 250
MAX_LINK_LABEL_BYTES = 140

DROP_TAGS = {
    "script",
    "style",
    "noscript",
    "svg",
    "iframe",
    "canvas",
    "template",
    "object",
    "embed",
    "video",
    "audio",
    "source",
    "track",
    "dialog",
    "head",
    "meta",
    "link",
}

READER_DROP_TAGS = {"nav", "footer", "aside", "form", "button", "select", "textarea"}

# Token-boundary anchored boilerplate patterns so words like "lead-story" or
# "stock-ticker" are never accidentally stripped.
BOILERPLATE_RE = re.compile(
    r"(?:^|[\s_-])(?:cookie|cookies|consent|gdpr|banner|popup|modal|sidebar|"
    r"breadcrumb|breadcrumbs|share|social|advert|ad|ads|promo|newsletter|"
    r"subscribe|skip-link|mw-editsection|mw-jump-link|navbox|catlinks|toc|"
    r"printfooter|vector-header)(?:$|[\s_-])",
    re.I,
)

HIDDEN_STYLE_RE = re.compile(r"display\s*:\s*none|visibility\s*:\s*hidden", re.I)

BLOCK_TAGS = {
    "p",
    "div",
    "section",
    "article",
    "main",
    "header",
    "center",
    "blockquote",
    "pre",
    "tr",
    "td",
    "th",
    "dt",
    "dd",
    "figure",
    "figcaption",
    "details",
    "summary",
    "address",
}

CONTAINER_TAGS = {"ul", "ol", "dl", "table", "tbody", "thead", "tfoot"}
HEADING_TAGS = {"h1": 1, "h2": 2, "h3": 3, "h4": 4, "h5": 5, "h6": 6}


@dataclass(frozen=True)
class TextRun:
    text: str


@dataclass(frozen=True)
class LinkRun:
    text: str
    href: str


Run = TextRun | LinkRun


@dataclass(frozen=True)
class Heading:
    level: int
    text: str


@dataclass(frozen=True)
class Paragraph:
    runs: list[Run] = field(default_factory=list)


@dataclass(frozen=True)
class ListItem:
    runs: list[Run] = field(default_factory=list)


@dataclass(frozen=True)
class ImageBlock:
    src: str
    alt: str


@dataclass(frozen=True)
class Rule:
    pass


Block = Heading | Paragraph | ListItem | ImageBlock | Rule


@dataclass(frozen=True)
class Document:
    url: str
    title: str
    mode: str
    blocks: list[Block]


def strip_illegal_xml(raw: str) -> str:
    """Remove characters illegal in XML 1.0 (WML 1.1 and XHTML-MP 1.0)."""
    return ILLEGAL_XML_RE.sub("", raw)


def clean_text(raw: str) -> str:
    """Normalize punctuation and whitespace for vintage phone screens."""
    s = raw.translate(PUNCT_MAP)
    s = ILLEGAL_XML_RE.sub("", s)
    return WS_RE.sub(" ", s).strip()


def _decode_bytes(raw: bytes, http_encoding: str = "") -> str:
    """Decode raw HTML/text bytes using HTTP charset, HTML <meta>, or UTF-8 fallback."""
    candidates: list[str] = []
    if http_encoding:
        candidates.append(http_encoding.strip())
    else:
        m = META_CHARSET_RE.search(raw[:4096])
        if m:
            candidates.append(m.group(1).decode("ascii", errors="ignore"))

    for enc in candidates:
        if not enc:
            continue
        try:
            return raw.decode(enc, errors="replace")
        except LookupError:
            continue

    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("windows-1252", errors="replace")


def _resolve_href(base_url: str, href: str | None) -> str | None:
    if not href:
        return None
    h = href.strip()
    if not h or h.startswith(("#", "javascript:", "mailto:", "tel:", "data:")):
        return None
    if "\\" in h:
        return None
    try:
        joined = urllib.parse.urljoin(base_url, h)
        parsed = urllib.parse.urlsplit(joined)
        host = parsed.hostname
    except ValueError:
        return None
    if parsed.scheme.lower() not in {"http", "https"} or not host:
        return None
    if "@" in parsed.netloc:
        return None
    return urllib.parse.urlunsplit(
        (parsed.scheme.lower(), parsed.netloc, parsed.path or "/", parsed.query, "")
    )


def _is_hidden(tag: Tag) -> bool:
    if tag.has_attr("hidden"):
        return True
    if str(tag.get("aria-hidden", "")).lower() == "true":
        return True
    style = str(tag.get("style", ""))
    if style and HIDDEN_STYLE_RE.search(style):
        return True
    return False


def _is_boilerplate(tag: Tag) -> bool:
    if tag.name in READER_DROP_TAGS:
        return True
    if tag.name in {"body", "html", "main", "article"}:
        return False
    role = str(tag.get("role", "")).lower()
    if role in {"navigation", "banner", "contentinfo", "complementary", "search"}:
        return True
    ident = " ".join(
        [str(tag.get("id", ""))] + [str(c) for c in (tag.get("class") or [])]
    )
    if ident and BOILERPLATE_RE.search(ident):
        # Do not drop huge main wrappers just because a class mentions a keyword
        if len(tag.get_text(" ", strip=True)) < 2500:
            return True
    return False


def _pick_reader_root(soup: BeautifulSoup) -> Tag:
    """Select the primary content container in O(N) time for reader mode."""
    body = soup.body or soup
    for selector in ("#mw-content-text", "article", "main", '[role="main"]'):
        found = body.select_one(selector)
        if found and len(found.get_text(" ", strip=True)) >= 120:
            return found

    # Single-pass O(N) scoring: accumulate paragraph text onto nearby ancestors
    p_scores: dict[int, float] = {}
    link_chars: dict[int, int] = {}
    nodes: dict[int, Tag] = {}

    for p in body.find_all("p", limit=600):
        txt_len = len(p.get_text(" ", strip=True))
        if txt_len < 20:
            continue
        a_len = sum(len(a.get_text(" ", strip=True)) for a in p.find_all("a"))
        parent = p.parent
        weight = 1.0
        for _ in range(5):
            if not isinstance(parent, Tag) or parent.name in {"body", "html"}:
                break
            if parent.name in {"div", "section"}:
                pid = id(parent)
                nodes[pid] = parent
                p_scores[pid] = p_scores.get(pid, 0.0) + txt_len * weight
                link_chars[pid] = link_chars.get(pid, 0) + a_len
                weight *= 0.65
            parent = parent.parent

    best_tag: Tag = body
    best_score = 0.0
    for pid, p_val in p_scores.items():
        if p_val < 120:
            continue
        ratio = min(link_chars.get(pid, 0) / max(1.0, p_val), 0.75)
        score = p_val * (1.0 - ratio)
        if score > best_score:
            best_score = score
            best_tag = nodes[pid]
    return best_tag


def _merge_runs(runs: Iterable[Run]) -> list[Run]:
    merged: list[Run] = []
    for run in runs:
        if isinstance(run, TextRun):
            txt = clean_text(run.text)
            if not txt:
                continue
            if merged and isinstance(merged[-1], TextRun):
                merged[-1] = TextRun(merged[-1].text + " " + txt)
            else:
                merged.append(TextRun(txt))
        else:
            txt = clean_text(run.text)
            if not txt:
                continue
            merged.append(LinkRun(txt, run.href))
    return merged


def _extract_inline_runs(
    node: Tag,
    base_url: str,
    *,
    active_href: str | None = None,
    link_budget: list[int],
    depth: int = 0,
) -> list[Run]:
    if depth >= MAX_DOM_DEPTH:
        txt = clean_text(node.get_text(" ", strip=True))
        if not txt:
            return []
        if active_href and link_budget[0] > 0:
            link_budget[0] -= 1
            return [LinkRun(txt, active_href)]
        return [TextRun(txt)]

    runs: list[Run] = []
    for child in node.children:
        if isinstance(child, (Comment, Doctype, ProcessingInstruction)):
            continue
        if isinstance(child, NavigableString):
            txt = clean_text(str(child))
            if txt:
                if active_href and link_budget[0] > 0:
                    link_budget[0] -= 1
                    runs.append(LinkRun(txt, active_href))
                else:
                    runs.append(TextRun(txt))
        elif isinstance(child, Tag):
            if child.name in DROP_TAGS or _is_hidden(child):
                continue
            if child.name == "a":
                href = _resolve_href(base_url, child.get("href")) or active_href
                txt = clean_text(child.get_text(" ", strip=True))
                if not txt:
                    img = child.find("img")
                    if img:
                        txt = clean_text(str(img.get("alt", "")))
                if txt and href and link_budget[0] > 0:
                    link_budget[0] -= 1
                    runs.append(LinkRun(txt, href))
                elif txt:
                    runs.append(TextRun(txt))
            elif child.name == "br":
                continue
            elif child.name == "img":
                alt = clean_text(str(child.get("alt", "")))
                if alt and len(alt) <= 60:
                    runs.append(TextRun(f"[{alt}]"))
            else:
                runs.extend(
                    _extract_inline_runs(
                        child,
                        base_url,
                        active_href=active_href,
                        link_budget=link_budget,
                        depth=depth + 1,
                    )
                )
    return _merge_runs(runs)


def _walk_blocks(
    node: Tag,
    base_url: str,
    blocks: list[Block],
    include_images: bool,
    seen_imgs: set[str],
    *,
    active_href: str | None = None,
    link_budget: list[int],
    depth: int = 0,
) -> None:
    if depth >= MAX_DOM_DEPTH:
        txt = clean_text(node.get_text(" ", strip=True))
        if txt:
            if active_href and link_budget[0] > 0:
                link_budget[0] -= 1
                blocks.append(Paragraph([LinkRun(txt, active_href)]))
            else:
                blocks.append(Paragraph([TextRun(txt)]))
        return

    inline_buf: list[Run] = []

    def flush_inline() -> None:
        nonlocal inline_buf
        merged = _merge_runs(inline_buf)
        if merged:
            blocks.append(Paragraph(merged))
        inline_buf = []

    for child in node.children:
        if isinstance(child, (Comment, Doctype, ProcessingInstruction)):
            continue
        if isinstance(child, NavigableString):
            txt = clean_text(str(child))
            if txt:
                if active_href and link_budget[0] > 0:
                    link_budget[0] -= 1
                    inline_buf.append(LinkRun(txt, active_href))
                else:
                    inline_buf.append(TextRun(txt))
            continue
        if not isinstance(child, Tag):
            continue
        name = child.name.lower() if child.name else ""
        if name in DROP_TAGS or _is_hidden(child):
            continue

        if name in HEADING_TAGS:
            flush_inline()
            txt = clean_text(child.get_text(" ", strip=True))
            if txt:
                if active_href and link_budget[0] > 0:
                    link_budget[0] -= 1
                    blocks.append(Paragraph([LinkRun(txt[:160], active_href)]))
                else:
                    blocks.append(Heading(HEADING_TAGS[name], txt[:160]))
        elif name == "hr":
            flush_inline()
            if blocks and not isinstance(blocks[-1], Rule):
                blocks.append(Rule())
        elif name == "li":
            flush_inline()
            runs = _extract_inline_runs(
                child,
                base_url,
                active_href=active_href,
                link_budget=link_budget,
                depth=depth + 1,
            )
            if runs:
                blocks.append(ListItem(runs))
        elif name == "img":
            if include_images:
                src = _resolve_href(base_url, child.get("src"))
                if src and src not in seen_imgs and len(seen_imgs) < 12:
                    seen_imgs.add(src)
                    flush_inline()
                    alt = clean_text(str(child.get("alt", "")))[:60] or "image"
                    blocks.append(ImageBlock(src=src, alt=alt))
        elif name == "a":
            href = _resolve_href(base_url, child.get("href")) or active_href
            # If the link wraps block children (e.g. BBC card), propagate active_href
            if child.find(list(BLOCK_TAGS | CONTAINER_TAGS | set(HEADING_TAGS))):
                flush_inline()
                _walk_blocks(
                    child,
                    base_url,
                    blocks,
                    include_images,
                    seen_imgs,
                    active_href=href,
                    link_budget=link_budget,
                    depth=depth + 1,
                )
            else:
                txt = clean_text(child.get_text(" ", strip=True))
                if txt and href and link_budget[0] > 0:
                    link_budget[0] -= 1
                    inline_buf.append(LinkRun(txt, href))
                elif txt:
                    inline_buf.append(TextRun(txt))
        elif name in CONTAINER_TAGS:
            flush_inline()
            _walk_blocks(
                child,
                base_url,
                blocks,
                include_images,
                seen_imgs,
                active_href=active_href,
                link_budget=link_budget,
                depth=depth + 1,
            )
        elif name == "p":
            flush_inline()
            if include_images:
                for img in child.find_all("img"):
                    src = _resolve_href(base_url, img.get("src"))
                    if src and src not in seen_imgs and len(seen_imgs) < 12:
                        seen_imgs.add(src)
                        alt = clean_text(str(img.get("alt", "")))[:60] or "image"
                        blocks.append(ImageBlock(src=src, alt=alt))
            runs = _extract_inline_runs(
                child,
                base_url,
                active_href=active_href,
                link_budget=link_budget,
                depth=depth + 1,
            )
            if runs:
                blocks.append(Paragraph(runs))
        elif name in BLOCK_TAGS:
            flush_inline()
            _walk_blocks(
                child,
                base_url,
                blocks,
                include_images,
                seen_imgs,
                active_href=active_href,
                link_budget=link_budget,
                depth=depth + 1,
            )
        elif name == "br":
            flush_inline()
        else:
            inline_buf.extend(
                _extract_inline_runs(
                    child,
                    base_url,
                    active_href=active_href,
                    link_budget=link_budget,
                    depth=depth + 1,
                )
            )

    flush_inline()


def convert_html(
    html_bytes: bytes,
    base_url: str,
    *,
    encoding: str = "",
    mode: str = "reader",
    include_images: bool = False,
) -> Document:
    """Convert raw HTML bytes into a clean structured Document."""
    mode = "full" if mode == "full" else "reader"
    html_text = _decode_bytes(html_bytes, encoding)
    soup = BeautifulSoup(html_text, "lxml")

    title = ""
    if soup.title and soup.title.string:
        title = clean_text(soup.title.string)[:80]
    if not title:
        h1 = soup.find("h1")
        if h1:
            title = clean_text(h1.get_text(" ", strip=True))[:80]
    if not title:
        title = clean_text(urllib.parse.urlsplit(base_url).hostname or base_url)[:80]

    for tag in list(soup.find_all(list(DROP_TAGS))):
        tag.decompose()

    if mode == "reader":
        root = _pick_reader_root(soup)
        for tag in list(root.find_all(True)):
            if tag.parent is None:
                continue
            if _is_hidden(tag) or _is_boilerplate(tag):
                tag.decompose()
    else:
        root = soup.body or soup
        for tag in list(root.find_all(True)):
            if tag.parent is None:
                continue
            if _is_hidden(tag):
                tag.decompose()

    blocks: list[Block] = []
    _walk_blocks(
        root,
        base_url,
        blocks,
        include_images,
        set(),
        link_budget=[MAX_LINKS_PER_PAGE],
    )

    if not blocks and mode == "reader":
        soup2 = BeautifulSoup(html_text, "lxml")
        for tag in list(soup2.find_all(list(DROP_TAGS))):
            tag.decompose()
        _walk_blocks(
            soup2.body or soup2,
            base_url,
            blocks,
            include_images,
            set(),
            link_budget=[MAX_LINKS_PER_PAGE],
        )

    return Document(url=base_url, title=title, mode=mode, blocks=blocks)


def convert_plaintext(body: bytes, base_url: str, encoding: str = "") -> Document:
    """Convert a plain text response into a structured Document."""
    text = _decode_bytes(body, encoding)
    title = clean_text(urllib.parse.urlsplit(base_url).hostname or base_url)[:80]
    blocks: list[Block] = []
    for para in re.split(r"\r?\n\s*\r?\n", text):
        cleaned = clean_text(para)
        if cleaned:
            blocks.append(Paragraph([TextRun(cleaned)]))
    return Document(url=base_url, title=title, mode="reader", blocks=blocks)


def _wml_escaped_bytes(text: str) -> int:
    """Return exact UTF-8 byte length after WML XML + '$' escaping."""
    n = len(text.encode("utf-8"))
    # Extra bytes added by escaping
    n += text.count("$")  # $ -> $$ (+1)
    n += text.count("&") * 4  # & -> &amp; (+4)
    n += text.count("<") * 3  # < -> &lt; (+3)
    n += text.count(">") * 3  # > -> &gt; (+3)
    n += text.count('"') * 5  # " -> &quot; (+5)
    n += text.count("'") * 5  # ' -> &#x27; (+5)
    return n


def _block_cost(block: Block, link_overhead: int = 58) -> int:
    """Estimate UTF-8 byte cost of a rendered block (safe for WML 1.1 budgets)."""
    if isinstance(block, Heading):
        return _wml_escaped_bytes(block.text) + 18
    if isinstance(block, Rule):
        return 12
    if isinstance(block, ImageBlock):
        return _wml_escaped_bytes(block.alt) + 64
    cost = 14
    for r in block.runs:
        if isinstance(r, TextRun):
            cost += _wml_escaped_bytes(r.text) + 1
        else:
            cost += _wml_escaped_bytes(r.text) + link_overhead
    return cost


def _split_long_text_bytes(text: str, max_bytes: int) -> list[str]:
    """Split text into word-safe pieces each under max_bytes after WML escaping."""
    if _wml_escaped_bytes(text) <= max_bytes:
        return [text]
    words = text.split(" ")
    out: list[str] = []
    cur: list[str] = []
    cur_bytes = 0

    for word in words:
        wbytes = _wml_escaped_bytes(word)
        if wbytes > max_bytes:
            if cur:
                out.append(" ".join(cur))
                cur = []
                cur_bytes = 0
            # Character-by-character split for very long unbroken token/CJK
            piece: list[str] = []
            pbytes = 0
            for ch in word:
                cb = _wml_escaped_bytes(ch)
                if piece and pbytes + cb > max_bytes:
                    out.append("".join(piece))
                    piece = [ch]
                    pbytes = cb
                else:
                    piece.append(ch)
                    pbytes += cb
            if piece:
                cur = ["".join(piece)]
                cur_bytes = pbytes
            continue

        add = wbytes + (1 if cur else 0)
        if cur and cur_bytes + add > max_bytes:
            out.append(" ".join(cur))
            cur = [word]
            cur_bytes = wbytes
        else:
            cur.append(word)
            cur_bytes += add

    if cur:
        out.append(" ".join(cur))
    return out or [text]


def _split_block(block: Block, max_bytes: int, link_overhead: int = 58) -> list[Block]:
    """Split an oversized Paragraph or ListItem so every piece fits max_bytes."""
    if _block_cost(block, link_overhead) <= max_bytes:
        return [block]
    if not isinstance(block, (Paragraph, ListItem)):
        return [block]

    cls = type(block)
    chunks: list[Block] = []
    current_runs: list[Run] = []
    current_cost = 14
    budget = max(120, max_bytes - 24)

    def flush() -> None:
        nonlocal current_runs, current_cost
        if current_runs:
            chunks.append(cls(current_runs))
            current_runs = []
            current_cost = 14

    for run in block.runs:
        if isinstance(run, LinkRun):
            label_limit = max(40, min(MAX_LINK_LABEL_BYTES, budget - link_overhead - 16))
            parts = _split_long_text_bytes(run.text, label_limit)
            for idx, part in enumerate(parts):
                rcost = _wml_escaped_bytes(part) + link_overhead
                if current_runs and current_cost + rcost > budget:
                    flush()
                label = part if idx == 0 else f"...{part}"
                current_runs.append(LinkRun(label, run.href))
                current_cost += rcost
        else:
            rcost = _wml_escaped_bytes(run.text) + 1
            if current_cost + rcost <= budget:
                current_runs.append(run)
                current_cost += rcost
            else:
                avail = budget - current_cost - 4
                if avail < 60:
                    flush()
                    avail = budget - current_cost - 4
                parts = _split_long_text_bytes(run.text, max(40, avail))
                if parts:
                    current_runs.append(TextRun(parts[0]))
                    flush()
                    for part in parts[1:]:
                        for sub in _split_long_text_bytes(part, max(60, budget - 16)):
                            chunks.append(cls([TextRun(sub)]))
    flush()
    return chunks or [block]


def paginate_blocks(
    blocks: list[Block],
    page: int,
    max_bytes: int,
    *,
    link_overhead: int = 58,
) -> tuple[list[Block], int, int]:
    """Split blocks into pages of at most max_bytes and return (slice, page, total)."""
    if not blocks:
        return [], 1, 1

    pages: list[list[Block]] = []
    cur: list[Block] = []
    cur_cost = 0

    for raw_block in blocks:
        for blk in _split_block(raw_block, max_bytes, link_overhead):
            cost = _block_cost(blk, link_overhead)
            if cur and cur_cost + cost > max_bytes:
                pages.append(cur)
                cur = []
                cur_cost = 0
            cur.append(blk)
            cur_cost += cost
    if cur:
        pages.append(cur)

    total = max(1, len(pages))
    clamped = max(1, min(page, total))
    return pages[clamped - 1], clamped, total
