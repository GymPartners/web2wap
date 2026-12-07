"""End-to-end WSGI tests verifying valid WML 1.1, XHTML-MP 1.0, HTML, and headers."""

from __future__ import annotations

import io
import json
import re
import unittest

from lxml import etree
from PIL import Image

from web2wap.app import Web2WapApp
from web2wap.config import Config
from web2wap.render import detect_markup, render_error, render_home, render_search_results
from web2wap.search import SearchResult
from web2wap.security import FetchResult


def _make_sample_jpeg() -> bytes:
    im = Image.new("RGB", (240, 160), (200, 40, 40))
    buf = io.BytesIO()
    im.save(buf, format="JPEG")
    return buf.getvalue()


SAMPLE_PAGE = (
    b"<html><head><title>Retro $100 Phone</title></head><body><article>"
    b"<h1>Hello WAP</h1>"
    + (b"<p>Price is $50 and here is a <a href='/next'>next page</a>. " * 25)
    + b"</p><img src='/photo.jpg' alt='phone'/></article></body></html>"
)

SECOND_PAGE = b"<html><head><title>Page Two</title></head><body><p>Reached page two.</p></body></html>"


def _mock_fetcher(url, **kwargs):
    if url.endswith("/photo.jpg"):
        return FetchResult(
            url=url,
            status=200,
            content_type="image/jpeg",
            body=_make_sample_jpeg(),
            encoding="",
        )
    if url.endswith("/not-an-image"):
        return FetchResult(
            url=url,
            status=200,
            content_type="text/html",
            body=b"<html>nope</html>",
            encoding="utf-8",
        )
    if url.endswith("/next"):
        return FetchResult(
            url=url,
            status=200,
            content_type="text/html",
            body=SECOND_PAGE,
            encoding="utf-8",
        )
    return FetchResult(
        url=url,
        status=200,
        content_type="text/html",
        body=SAMPLE_PAGE,
        encoding="utf-8",
    )


def _call_wsgi(app, path, query="", accept="text/vnd.wap.wml", method="GET", body=b""):
    captured = {}

    def start_response(status, headers):
        captured["status"] = status
        captured["headers"] = dict(headers)

    environ = {
        "REQUEST_METHOD": method,
        "PATH_INFO": path,
        "QUERY_STRING": query,
        "HTTP_ACCEPT": accept,
        "CONTENT_LENGTH": str(len(body)),
        "wsgi.input": io.BytesIO(body),
    }
    chunks = list(app(environ, start_response))
    return captured["status"], captured["headers"], b"".join(chunks)


def _parse_strict_xml(data: bytes):
    parser = etree.XMLParser(load_dtd=False, resolve_entities=False)
    return etree.fromstring(data, parser=parser)


class WsgiTests(unittest.TestCase):
    def setUp(self):
        self.app = Web2WapApp(config=Config(wml_chunk_chars=500), fetcher=_mock_fetcher)

    def test_health_and_security_headers(self):
        status, headers, body = _call_wsgi(self.app, "/health")
        self.assertEqual(status, "200 OK")
        self.assertEqual(headers["Content-Type"], "application/json")
        self.assertEqual(headers["X-Frame-Options"], "DENY")
        self.assertEqual(headers["Referrer-Policy"], "no-referrer")
        self.assertIn("default-src 'none'", headers["Content-Security-Policy"])
        self.assertTrue(json.loads(body)["ok"])

    def test_detect_markup_vintage_phones_vs_desktop(self):
        self.assertEqual(detect_markup("text/vnd.wap.wml"), "wml")
        self.assertEqual(
            detect_markup("text/vnd.wap.wml, application/vnd.wap.wmlc, text/html;q=0.1"),
            "wml",
        )
        self.assertEqual(
            detect_markup("application/xhtml+xml, text/vnd.wap.wml, text/html;q=0.5"),
            "xhtml",
        )
        self.assertEqual(
            detect_markup("text/html, application/xhtml+xml, text/vnd.wap.wml"),
            "xhtml",
        )
        self.assertEqual(
            detect_markup("application/vnd.wap.xhtml+xml, text/html"),
            "xhtml",
        )
        self.assertEqual(
            detect_markup("text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"),
            "html",
        )

    def test_home_auto_detects_wml_xhtml_html_and_xhtml_form_valid(self):
        status, headers, body = _call_wsgi(self.app, "/", accept="text/vnd.wap.wml")
        self.assertEqual(status, "200 OK")
        self.assertIn("text/vnd.wap.wml", headers["Content-Type"])
        root = _parse_strict_xml(body)
        self.assertEqual(root.tag, "wml")

        # XHTML-MP with forced fmt must NOT place <input> directly under <form>
        status, headers, body = _call_wsgi(
            self.app, "/", query="fmt=xhtml", accept="application/vnd.wap.xhtml+xml"
        )
        self.assertIn("application/vnd.wap.xhtml+xml", headers["Content-Type"])
        root = _parse_strict_xml(body)
        ns = {"x": "http://www.w3.org/1999/xhtml"}
        form = root.find(".//x:form", ns)
        self.assertIsNotNone(form)
        direct_inputs = form.findall("x:input", ns)
        self.assertEqual(direct_inputs, [])

        # Desktop browser -> HTML
        status, headers, body = _call_wsgi(
            self.app, "/", accept="text/html,application/xhtml+xml"
        )
        self.assertIn("text/html", headers["Content-Type"])

    def test_wml_converts_escapes_dollar_paginates_and_stays_under_1400_bytes(self):
        status, headers, body = _call_wsgi(
            self.app, "/go", query="q=example.com", accept="text/vnd.wap.wml"
        )
        self.assertEqual(status, "200 OK")
        self.assertIn("text/vnd.wap.wml", headers["Content-Type"])
        self.assertLessEqual(len(body), 1400)
        _parse_strict_xml(body)
        text = body.decode("utf-8")
        self.assertIn("$$100", text)
        self.assertIn("$$50", text)
        # WML document tools include Pics toggle for WBMP images
        self.assertIn("Pics", text)

        m = re.search(r'href="(/p/[A-Za-z0-9_-]+\?p=2)"', text)
        self.assertIsNotNone(m, f"Expected Next page link in:\n{text}")

        p2_path, p2_q = m.group(1).split("?", 1)
        status2, _, body2 = _call_wsgi(
            self.app, p2_path, query=p2_q, accept="text/vnd.wap.wml"
        )
        self.assertEqual(status2, "200 OK")
        self.assertLessEqual(len(body2), 1400)
        _parse_strict_xml(body2)
        self.assertIn("Prev", body2.decode("utf-8"))

        lm = re.search(r'href="(/l/[A-Za-z0-9_-]+)"', text)
        self.assertIsNotNone(lm)
        status3, _, body3 = _call_wsgi(
            self.app, lm.group(1), accept="text/vnd.wap.wml"
        )
        self.assertEqual(status3, "200 OK")
        _parse_strict_xml(body3)
        self.assertIn("Reached page two.", body3.decode("utf-8"))

    def test_control_chars_stripped_in_error_and_search_xml(self):
        err_wml = render_error(
            "wml", "Bad \x00\x07\x0b\ufffe host", site_title="web2wap", forced_fmt=""
        ).encode("utf-8")
        _parse_strict_xml(err_wml)

        sr_wml = render_search_results(
            "wml",
            "test\x00\x07query" * 20,
            [
                SearchResult(
                    title=f"Result {i} & 'test' $5",
                    url=f"https://example.com/{i}",
                    snippet="Snippet text " * 10,
                )
                for i in range(6)
            ],
            site_title="web2wap",
            forced_fmt="wml",
            link_url=lambda u: "/l/AbCdEf12?m=full&img=1&fmt=wml",
            page=2,
            per_page=4,
        ).encode("utf-8")
        _parse_strict_xml(sr_wml)
        self.assertLessEqual(len(sr_wml), 1400)

    def test_post_on_go_works(self):
        status, _, body = _call_wsgi(
            self.app,
            "/go",
            method="POST",
            body=b"q=example.com",
            accept="text/vnd.wap.wml",
        )
        self.assertEqual(status, "200 OK")
        _parse_strict_xml(body)
        self.assertIn("Hello WAP", body.decode("utf-8"))

    def test_xhtml_images_and_img_endpoint_and_non_image_415(self):
        status, _, body = _call_wsgi(
            self.app,
            "/go",
            query="q=example.com&img=1",
            accept="application/vnd.wap.xhtml+xml",
        )
        self.assertEqual(status, "200 OK")
        _parse_strict_xml(body)
        m = re.search(r'src="(/img\?t=[A-Za-z0-9_-]+&amp;f=gif)"', body.decode("utf-8"))
        self.assertIsNotNone(m)
        img_q = m.group(1).split("?", 1)[1].replace("&amp;", "&")
        istatus, iheaders, ibody = _call_wsgi(self.app, "/img", query=img_q)
        self.assertEqual(istatus, "200 OK")
        self.assertEqual(iheaders["Content-Type"], "image/gif")
        self.assertTrue(ibody.startswith(b"GIF8"))

        # Non-image upstream must return 415 text/plain, NOT 200 WML
        bad_tok = self.app.img_tokens.shorten("https://example.com/not-an-image")
        bstatus, bheaders, _ = _call_wsgi(
            self.app, "/img", query=f"t={bad_tok}&f=jpg", accept="text/vnd.wap.wml"
        )
        self.assertEqual(bstatus, "415 Unsupported Media Type")
        self.assertIn("text/plain", bheaders["Content-Type"])

    def test_base_path_and_proxy_script_name(self):
        app = Web2WapApp(
            config=Config(trust_proxy_headers=True), fetcher=_mock_fetcher
        )
        captured = {}

        def sr(status, headers):
            captured["status"] = status

        env = {
            "REQUEST_METHOD": "GET",
            "PATH_INFO": "/web/go",
            "QUERY_STRING": "q=example.com&img=1",
            "HTTP_ACCEPT": "application/vnd.wap.xhtml+xml",
            "HTTP_X_SCRIPT_NAME": "/web",
            "CONTENT_LENGTH": "0",
            "wsgi.input": io.BytesIO(b""),
        }
        body = b"".join(app(env, sr)).decode("utf-8")
        self.assertEqual(captured["status"], "200 OK")
        self.assertIn('href="/web/l/', body)
        self.assertIn('href="/web/p/', body)
        self.assertIn('src="/web/img?t=', body)
        self.assertIn('href="/web/"', body)

    def test_real_ssrf_block_returns_valid_wml_error(self):
        real_app = Web2WapApp()
        status, headers, body = _call_wsgi(
            real_app,
            "/go",
            query="q=http://192.168.1.1/",
            accept="text/vnd.wap.wml",
        )
        self.assertEqual(status, "200 OK")
        self.assertIn("text/vnd.wap.wml", headers["Content-Type"])
        _parse_strict_xml(body)
        self.assertIn("Private or local addresses are blocked", body.decode("utf-8"))


if __name__ == "__main__":
    unittest.main()
