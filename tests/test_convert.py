"""Tests for HTML conversion, pagination, and search parsing."""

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
    <p>Cost was $299 with \xe2\x80\x9csmart quotes\xe2\x80\x9d and a
       <a href="/wiki/WAP">WAP link</a>.</p>
    <p style="display:none">Hidden secret text</p>
    <img src="/pics/7110.jpg" alt="Nokia 7110"/>
    <script>alert('bad');</script>
  </article>
  <footer>Copyright footer</footer>
</body>
</html>
"""


class ConvertTests(unittest.TestCase):
    def test_reader_mode_strips_boilerplate_and_scripts(self):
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
        self.assertNotIn("alert", all_text)
        self.assertNotIn("Copyright footer", all_text)

        # Relative link and image resolved against base_url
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

    def test_pagination_splits_long_article(self):
        long_p = " ".join(f"word{i}" for i in range(400))
        html = f"<html><body><article><p>{long_p}</p></article></body></html>".encode()
        doc = convert_html(html, "https://example.com/long")
        p1, cur, total = paginate_blocks(doc.blocks, 1, 600)
        self.assertGreater(total, 3)
        self.assertEqual(cur, 1)
        self.assertTrue(p1)
        p_last, cur_last, total_last = paginate_blocks(doc.blocks, 999, 600)
        self.assertEqual(cur_last, total_last)
        self.assertTrue(p_last)

    def test_plaintext_conversion(self):
        doc = convert_plaintext(b"First para.\n\nSecond para.", "https://example.com/a.txt")
        self.assertEqual(len(doc.blocks), 2)

    def test_ddg_parser_unwraps_links(self):
        ddg = b"""
        <div class="result">
          <a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fen.wikipedia.org%2Fwiki%2FWAP">WAP - Wikipedia</a>
          <a class="result__snippet">Wireless Application Protocol overview.</a>
        </div>
        """
        results = parse_ddg_html(ddg)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].url, "https://en.wikipedia.org/wiki/WAP")
        self.assertEqual(results[0].title, "WAP - Wikipedia")
        self.assertIn("Wireless Application Protocol", results[0].snippet)


if __name__ == "__main__":
    unittest.main()
