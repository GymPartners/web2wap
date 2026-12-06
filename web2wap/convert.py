"""HTML cleaner, content extractor, structured block builder, and paginator."""

from __future__ import annotations

import re
import urllib.parse
from dataclasses import dataclass, field
from typing import Iterable

from bs4 import BeautifulSoup, NavigableString, Tag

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

# XML 1.0 illegal control characters (everything < 0x20 except tab, LF, CR)
ILLEGAL_XML_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
WS_RE = re.compile(r"\s+")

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

BOILERPLATE_RE = re.compile(
    r"(cookie|consent|gdpr|banner|popup|modal|sidebar|breadcrumb|share|social|"
    r"advert|ad-|ads-|promo|newsletter|subscribe|skip-link|mw-editsection|"
    r"mw-jump-link|navbox|catlinks|toc|printfooter|vector-header)",
    re.I,
)

HIDDEN_STYLE_RE = re.compile(r"display\s*:\s*none|visibility\s*:\s*hidden", re.I)

BLOCK_TAGS = {
    "p",
    "div",
    "section",
    "article",
    "main",
    "blockquote",
    "pre",
    "tr",
    "dt",
    "dd",
    "figcaption",
}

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


def clean_text(raw: str) -> str:
    """Normalize punctuation and whitespace for vintage phone screens."""
    s = raw.translate(PUNCT_MAP)
    s = ILLEGAL_XML_RE.sub("", s)
    return WS_RE.sub(" ", s).strip()


def _resolve_href(base_url: str, href: str | None) -> str | None:
    if not href:
        return None
    h = href.strip()
    if not h or h.startswith(("#", "javascript:", "mailto:", "tel:", "data:")):
        return None
    joined = urllib.parse.urljoin(base_url, h)
    parsed = urllib.parse.urlsplit(joined)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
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
    """Select the primary content container for reader mode."""
    body = soup.body or soup
    # Prefer Wikipedia or semantic main/article containers when populated
    for selector in ("#mw-content-text", "article", "main", '[role="main"]'):
        found = body.select_one(selector)
        if found and len(found.get_text(" ", strip=True)) >= 120:
            return found

    # Otherwise score candidate divs/sections by paragraph text density
    best_tag: Tag = body
    best_score = 0.0
    for cand in body.find_all(["div", "section"], limit=120):
        p_text = sum(len(p.get_text(" ", strip=True)) for p in cand.find_all("p"))
        if p_text < 120:
            continue
        links = cand.find_all("a")
        link_text = sum(len(a.get_text(" ", strip=True)) for a in links)
        total_text = max(1, len(cand.get_text(" ", strip=True)))
        link_ratio = link_text / total_text
        score = p_text * (1.0 - min(link_ratio, 0.75))
        if score > best_score:
            best_score = score
            best_tag = cand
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


def _extract_inline_runs(node: Tag, base_url: str) -> list[Run]:
    runs: list[Run] = []
    for child in node.children:
        if isinstance(child, NavigableString):
            txt = clean_text(str(child))
            if txt:
                runs.append(TextRun(txt))
        elif isinstance(child, Tag):
            if child.name in DROP_TAGS or _is_hidden(child):
                continue
            if child.name == "a":
                href = _resolve_href(base_url, child.get("href"))
                txt = clean_text(child.get_text(" ", strip=True))
                if not txt:
                    img = child.find("img")
                    if img:
                        txt = clean_text(str(img.get("alt", "")))
                if txt and href:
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
                runs.extend(_extract_inline_runs(child, base_url))
    return _merge_runs(runs)


def _walk_blocks(
    node: Tag,
    base_url: str,
    blocks: list[Block],
    include_images: bool,
    seen_imgs: set[str],
) -> None:
    inline_buf: list[Run] = []

    def flush_inline() -> None:
        nonlocal inline_buf
        merged = _merge_runs(inline_buf)
        if merged:
            blocks.append(Paragraph(merged))
        inline_buf = []

    for child in node.children:
        if isinstance(child, NavigableString):
            txt = clean_text(str(child))
            if txt:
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
                blocks.append(Heading(HEADING_TAGS[name], txt[:160]))
        elif name == "hr":
            flush_inline()
            if blocks and not isinstance(blocks[-1], Rule):
                blocks.append(Rule())
        elif name == "li":
            flush_inline()
            runs = _extract_inline_runs(child, base_url)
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
            # If the link wraps block children, recurse; otherwise treat inline.
            if child.find(list(BLOCK_TAGS | set(HEADING_TAGS))):
                flush_inline()
                _walk_blocks(child, base_url, blocks, include_images, seen_imgs)
            else:
                href = _resolve_href(base_url, child.get("href"))
                txt = clean_text(child.get_text(" ", strip=True))
                if txt and href:
                    inline_buf.append(LinkRun(txt, href))
                elif txt:
                    inline_buf.append(TextRun(txt))
        elif name in {"ul", "ol", "dl", "table", "tbody", "thead"}:
            flush_inline()
            _walk_blocks(child, base_url, blocks, include_images, seen_imgs)
        elif name == "p":
            flush_inline()
            if include_images:
                for img in child.find_all("img"):
                    src = _resolve_href(base_url, img.get("src"))
                    if src and src not in seen_imgs and len(seen_imgs) < 12:
                        seen_imgs.add(src)
                        alt = clean_text(str(img.get("alt", "")))[:60] or "image"
                        blocks.append(ImageBlock(src=src, alt=alt))
            runs = _extract_inline_runs(child, base_url)
            if runs:
                blocks.append(Paragraph(runs))
        elif name in BLOCK_TAGS:
            flush_inline()
            _walk_blocks(child, base_url, blocks, include_images, seen_imgs)
        elif name == "br":
            flush_inline()
        else:
            inline_buf.extend(_extract_inline_runs(child, base_url))

    flush_inline()


def convert_html(
    html_bytes: bytes,
    base_url: str,
    *,
    encoding: str = "utf-8",
    mode: str = "reader",
    include_images: bool = False,
) -> Document:
    """Convert raw HTML bytes into a clean structured Document."""
    mode = "full" if mode == "full" else "reader"
    try:
        html_text = html_bytes.decode(encoding, errors="replace")
    except LookupError:
        html_text = html_bytes.decode("utf-8", errors="replace")

    soup = BeautifulSoup(html_text, "lxml")

    title = ""
    if soup.title and soup.title.string:
        title = clean_text(soup.title.string)[:80]
    if not title:
        h1 = soup.find("h1")
        if h1:
            title = clean_text(h1.get_text(" ", strip=True))[:80]
    if not title:
        title = urllib.parse.urlsplit(base_url).hostname or base_url

    for tag in list(soup.find_all(list(DROP_TAGS))):
        tag.decompose()

    if mode == "reader":
        root = _pick_reader_root(soup)
        # Prune boilerplate inside the chosen container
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
    _walk_blocks(root, base_url, blocks, include_images, set())

    # Fallback: if reader mode stripped everything, retry full body
    if not blocks and mode == "reader":
        soup2 = BeautifulSoup(html_text, "lxml")
        for tag in list(soup2.find_all(list(DROP_TAGS))):
            tag.decompose()
        _walk_blocks(soup2.body or soup2, base_url, blocks, include_images, set())

    return Document(url=base_url, title=title, mode=mode, blocks=blocks)


def convert_plaintext(body: bytes, base_url: str, encoding: str = "utf-8") -> Document:
    """Convert a plain text response into a structured Document."""
    try:
        text = body.decode(encoding, errors="replace")
    except LookupError:
        text = body.decode("utf-8", errors="replace")
    title = urllib.parse.urlsplit(base_url).hostname or base_url
    blocks: list[Block] = []
    for para in re.split(r"\r?\n\s*\r?\n", text):
        cleaned = clean_text(para)
        if cleaned:
            blocks.append(Paragraph([TextRun(cleaned)]))
    return Document(url=base_url, title=title, mode="reader", blocks=blocks)


def _block_cost(block: Block) -> int:
    """Estimate character weight of a block (accounting for WML markup overhead)."""
    if isinstance(block, Heading):
        return len(block.text) + 18
    if isinstance(block, Rule):
        return 12
    if isinstance(block, ImageBlock):
        return len(block.alt) + 60
    runs = block.runs
    cost = 14
    for r in runs:
        if isinstance(r, TextRun):
            cost += len(r.text) + 1
        else:
            # Link tag overhead in WML with short token href
            cost += len(r.text) + 32
    return cost


def _split_long_text(text: str, limit: int) -> list[str]:
    """Split a long plain-text string into word-safe pieces under limit."""
    if len(text) <= limit:
        return [text]
    out: list[str] = []
    rest = text
    while len(rest) > limit:
        cut = rest.rfind(". ", 0, limit)
        if cut < limit // 2:
            cut = rest.rfind(" ", 0, limit)
        if cut <= 0:
            cut = limit
        else:
            if rest[cut : cut + 2] == ". ":
                cut += 1
        out.append(rest[:cut].strip())
        rest = rest[cut:].strip()
    if rest:
        out.append(rest)
    return out


def _split_block(block: Block, max_chars: int) -> list[Block]:
    """Split an oversized Paragraph or ListItem across multiple smaller blocks."""
    if _block_cost(block) <= max_chars:
        return [block]
    if not isinstance(block, (Paragraph, ListItem)):
        return [block]

    cls = type(block)
    chunks: list[Block] = []
    current_runs: list[Run] = []
    current_cost = 14
    budget = max(120, max_chars - 40)

    def flush() -> None:
        nonlocal current_runs, current_cost
        if current_runs:
            chunks.append(cls(current_runs))
            current_runs = []
            current_cost = 14

    for run in block.runs:
        if isinstance(run, LinkRun):
            rcost = len(run.text) + 32
            if current_runs and current_cost + rcost > budget:
                flush()
            current_runs.append(run)
            current_cost += rcost
        else:
            rcost = len(run.text) + 1
            if current_cost + rcost <= budget:
                current_runs.append(run)
                current_cost += rcost
            else:
                avail = max(80, budget - current_cost)
                parts = _split_long_text(run.text, avail)
                if parts:
                    current_runs.append(TextRun(parts[0]))
                    flush()
                    for part in parts[1:]:
                        for sub in _split_long_text(part, budget):
                            chunks.append(cls([TextRun(sub)]))
    flush()
    return chunks or [block]


def paginate_blocks(
    blocks: list[Block], page: int, max_chars: int
) -> tuple[list[Block], int, int]:
    """Split blocks into pages of at most max_chars and return (slice, page, total)."""
    if not blocks:
        return [], 1, 1

    pages: list[list[Block]] = []
    cur: list[Block] = []
    cur_cost = 0

    for raw_block in blocks:
        for blk in _split_block(raw_block, max_chars):
            cost = _block_cost(blk)
            if cur and cur_cost + cost > max_chars:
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
