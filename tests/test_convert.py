"""Tests for HTML conversion, pagination, layout tables, cards, and search parsing."""

from __future__ import annotations

import unittest

from web2wap.convert import (
    Heading,
    ImageBlock,
    LinkRun,
    Paragraph,
    convert_html,
    convert_plaintext,
    paginate_blocks,
)
from web2wap.search import parse_ddg_html

SAMPLE_HTML = b"""<!DOCTYPE html>
<html>
<head><title>Nokia 7110 \xe2\x80\x94 Retro Test</title></head>
<body>
  <nav><a href="/nav1">Home Nav</a> <a href="/nav2">About Nav</a></nav>
  <div class="cookie-banner">Accept all cookies!</div>
  <article>
    <h1>The Matrix Phone</h1>
    <div class="lead-story">
      <p>Cost was $299 with \xe2\x80\x9csmart quotes\xe2\x80\x9d and a
         <a href="/wiki/WAP">WAP link</a>.</p>
    </div>
    <p style="display:none">Hidden secret text</p>
    <!-- sp:end-feature:navbar secret html comment -->
    <img src="/pics/7110.jpg" alt="Nokia 7110"/>
    <script>alert('bad');</script>
  </article>
  <footer>Copyright footer</footer>
</body>
</html>
"""


class ConvertTests(unittest.TestCase):
    def test_reader_mode_strips_boilerplate_keeps_lead_story(self):
        doc = convert_html(
            SAMPLE_HTML, "https://example.com/page", mode="reader", include_images=True
        )
        self.assertEqual(doc.title, "Nokia 7110 - Retro Test")
        all_text = " ".join(
            b.text
            if isinstance(b, Heading)
            else " ".join(r.text for r in b.runs)
            if hasattr(b, "runs")
            else ""
            for b in doc.blocks
        )
        self.assertIn("The Matrix Phone", all_text)
        self.assertIn('Cost was $299 with "smart quotes"', all_text)
        self.assertNotIn("Home Nav", all_text)
        self.assertNotIn("Accept all cookies", all_text)
        self.assertNotIn("Hidden secret text", all_text)
        self.assertNotIn("sp:end-feature", all_text)
        self.assertNotIn("alert", all_text)
        self.assertNotIn("Copyright footer", all_text)

        links = [
            r.href
            for b in doc.blocks
            if isinstance(b, Paragraph)
            for r in b.runs
            if isinstance(r, LinkRun)
        ]
        self.assertEqual(links, ["https://example.com/wiki/WAP"])
        imgs = [b for b in doc.blocks if isinstance(b, ImageBlock)]
        self.assertEqual(len(imgs), 1)
        self.assertEqual(imgs[0].src, "https://example.com/pics/7110.jpg")

    def test_full_mode_keeps_nav_links(self):
        doc = convert_html(SAMPLE_HTML, "https://example.com/page", mode="full")
        links = [
            r.href
            for b in doc.blocks
            if hasattr(b, "runs")
            for r in b.runs
            if isinstance(r, LinkRun)
        ]
        self.assertIn("https://example.com/nav1", links)
        self.assertIn("https://example.com/wiki/WAP", links)

    def test_hacker_news_layout_table_splits_into_blocks(self):
        rows = "".join(
            f"<tr><td><a href='https://site{i}.test/'>Story {i}</a></td></tr>"
            for i in range(10)
        )
        hn_html = f"<html><body><center><table>{rows}</table></center></body></html>".encode()
        doc = convert_html(hn_html, "https://news.ycombinator.com/", mode="full")
        self.assertGreaterEqual(len(doc.blocks), 10)

    def test_bbc_card_block_wrapping_anchor_preserves_href(self):
        bbc_html = (
            b"<html><body><main>"
            b"<a href='/news/uk-12345'><div><h3>Big UK Headline</h3>"
            b"<p>Short summary text.</p></div></a>"
            b"</main></body></html>"
        )
        doc = convert_html(bbc_html, "https://www.bbc.co.uk/news", mode="reader")
        links = [
            r.href
            for b in doc.blocks
            if hasattr(b, "runs")
            for r in b.runs
            if isinstance(r, LinkRun)
        ]
        self.assertIn("https://www.bbc.co.uk/news/uk-12345", links)

    def test_deeply_nested_html_does_not_hit_recursion_error(self):
        deep_divs = b"<html><body>" + b"<div>" * 1000 + b"hi" + b"</div>" * 1000 + b"</body></html>"
        doc = convert_html(deep_divs, "https://example.com/deep", mode="full")
        self.assertTrue(doc.blocks)

        deep_spans = b"<html><body><p>" + b"<span>" * 1000 + b"hi" + b"</span>" * 1000 + b"</p></body></html>"
        doc2 = convert_html(deep_spans, "https://example.com/deep2", mode="full")
        self.assertTrue(doc2.blocks)

    def test_meta_charset_decoding(self):
        latin1 = (
            b'<html><head><meta charset="windows-1252"><title>Caf\xe9</title></head>'
            b"<body><p>Price: \xa35</p></body></html>"
        )
        doc = convert_html(latin1, "https://example.com/uk", encoding="")
        self.assertEqual(doc.title, "Café")
        self.assertIn("£5", doc.blocks[0].runs[0].text)

    def test_pagination_respects_multibyte_utf8_and_long_links(self):
        # CJK 3-byte characters
        cjk = "日本語テスト文字列" * 80
        html = f"<html><body><article><p>{cjk}</p></article></body></html>".encode("utf-8")
        doc = convert_html(html, "https://example.com/jp")
        p1, cur, total = paginate_blocks(doc.blocks, 1, 680)
        self.assertGreater(total, 2)
        p1_bytes = sum(len(r.text.encode("utf-8")) for b in p1 for r in b.runs)
        self.assertLessEqual(p1_bytes, 680)

        # Oversized single <a> link (1500 chars)
        big_link = "a" * 1500
        html2 = f"<html><body><article><p><a href='/x'>{big_link}</a></p></article></body></html>".encode()
        doc2 = convert_html(html2, "https://example.com/biglink")
        p1_link, _, total_link = paginate_blocks(doc2.blocks, 1, 680)
        self.assertGreater(total_link, 2)
        p1_link_len = sum(len(r.text) for b in p1_link for r in b.runs)
        self.assertLess(p1_link_len, 680)

    def test_plaintext_conversion_strips_illegal_xml_nonchars(self):
        doc = convert_plaintext(
            "First\ufffe para.\n\nSecond\uffff para.".encode("utf-8"),
            "https://example.com/a.txt",
        )
        self.assertEqual(len(doc.blocks), 2)
        self.assertNotIn("\ufffe", doc.blocks[0].runs[0].text)
        self.assertNotIn("\uffff", doc.blocks[1].runs[0].text)

    def test_ddg_parser_unwraps_links_and_blocks_private_or_bad(self):
        ddg = b"""
        <div class="result result--ad">
          <a class="result__a" href="https://ads.example.com/buy">Sponsored Ad</a>
        </div>
        <div class="result">
          <a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fen.wikipedia.org%2Fwiki%2FWAP">WAP - Wikipedia</a>
          <a class="result__snippet">Wireless Application Protocol overview.</a>
        </div>
        <div class="result">
          <a class="result__a" href="//duckduckgo.com/l/?uddg=http%3A%2F%2F127.0.0.1%2Fadmin">Local Admin</a>
        </div>
        <div class="result">
          <a class="result__a" href="//javascript:alert(1)">Bad JS</a>
        </div>
        """
        results = parse_ddg_html(ddg)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].url, "https://en.wikipedia.org/wiki/WAP")


if __name__ == "__main__":
    unittest.main()
