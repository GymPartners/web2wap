"""Tests for the Bing parser and the search engine fallback order."""

import base64
import unittest

from web2wap.search import SearchBlocked, parse_bing_html, search_web
from web2wap.security import FetchResult


def _bing_href(target: str) -> str:
    enc = base64.urlsafe_b64encode(target.encode()).decode().rstrip("=")
    return f"https://www.bing.com/ck/a?!&amp;&amp;p=abc&amp;u=a1{enc}&amp;ntb=1"


BING_HTML = f"""
<html><body><ol id="b_results">
<li class="b_algo"><h2><a href="{_bing_href('https://en.wikipedia.org/wiki/Nokia_3310')}">Nokia 3310 - Wikipedia</a></h2>
<div class="b_caption"><p>The Nokia 3310 is a GSM mobile phone.</p></div></li>
<li class="b_algo"><h2><a href="{_bing_href('http://127.0.0.1/admin')}">Local admin</a></h2></li>
<li class="b_algo"><h2><a href="https://www.bing.com/ck/a?u=a1!!!notbase64">Broken</a></h2></li>
<li class="b_algo"><h2><a href="https://example.org/direct">Direct link</a></h2></li>
<li class="b_algo"><h2><a href="{_bing_href('https://shop.example.com/b/x?msockid=abc123&page=2')}">Shop</a></h2></li>
</ol></body></html>
""".encode()

DDG_OK = b"""
<div class="result"><a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com%2F">Example</a>
<a class="result__snippet">Snippet</a></div>
"""
DDG_BLOCKED = b"<html><body>anomaly detected, please solve the challenge</body></html>"


def _fake_fetcher(pages: dict[str, bytes], calls: list[str]):
    def fetch(url, **_kw):
        calls.append(url)
        for prefix, body in pages.items():
            if url.startswith(prefix):
                return FetchResult(url=url, status=200, content_type="text/html", body=body, encoding="utf-8")
        raise AssertionError(f"unexpected fetch {url}")

    return fetch


class BingParserTests(unittest.TestCase):
    def test_unwraps_redirects_and_drops_unsafe(self):
        results = parse_bing_html(BING_HTML)
        self.assertEqual(
            [r.url for r in results],
            [
                "https://en.wikipedia.org/wiki/Nokia_3310",
                "https://example.org/direct",
                "https://shop.example.com/b/x?page=2",
            ],
        )
        self.assertEqual(results[0].title, "Nokia 3310 - Wikipedia")
        self.assertIn("GSM", results[0].snippet)


class FallbackTests(unittest.TestCase):
    def test_falls_back_to_bing_when_ddg_blocks(self):
        calls: list[str] = []
        fetch = _fake_fetcher(
            {"https://html.duckduckgo.com/": DDG_BLOCKED, "https://www.bing.com/": BING_HTML},
            calls,
        )
        results = search_web("nokia 3310", fetcher=fetch)
        self.assertEqual(results[0].url, "https://en.wikipedia.org/wiki/Nokia_3310")
        self.assertEqual(len(calls), 2)

    def test_uses_ddg_first_when_it_works(self):
        calls: list[str] = []
        fetch = _fake_fetcher({"https://html.duckduckgo.com/": DDG_OK}, calls)
        results = search_web("example", fetcher=fetch)
        self.assertEqual(results[0].url, "https://example.com/")
        self.assertEqual(len(calls), 1)

    def test_raises_blocked_when_every_engine_blocks(self):
        fetch = _fake_fetcher(
            {"https://html.duckduckgo.com/": DDG_BLOCKED, "https://www.bing.com/": b"captcha"},
            [],
        )
        with self.assertRaises(SearchBlocked):
            search_web("anything", fetcher=fetch)

    def test_engine_order_is_configurable(self):
        calls: list[str] = []
        fetch = _fake_fetcher({"https://www.bing.com/": BING_HTML}, calls)
        search_web("nokia", fetcher=fetch, engines=("bing",))
        self.assertTrue(calls[0].startswith("https://www.bing.com/"))


if __name__ == "__main__":
    unittest.main()
