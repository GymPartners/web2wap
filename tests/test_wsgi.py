"""End-to-end WSGI tests verifying valid WML 1.1, XHTML-MP 1.0, and HTML."""

from __future__ import annotations

import io
import json
import re
import unittest

from lxml import etree
from PIL import Image

from web2wap.app import Web2WapApp
from web2wap.config import Config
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

    def test_health(self):
        status, headers, body = _call_wsgi(self.app, "/health")
        self.assertEqual(status, "200 OK")
        self.assertEqual(headers["Content-Type"], "application/json")
        self.assertTrue(json.loads(body)["ok"])

    def test_home_auto_detects_wml_xhtml_html(self):
        # WAP 1.x phone -> WML 1.1 valid XML
        status, headers, body = _call_wsgi(
            self.app, "/", accept="text/vnd.wap.wml"
        )
        self.assertEqual(status, "200 OK")
        self.assertIn("text/vnd.wap.wml", headers["Content-Type"])
        root = _parse_strict_xml(body)
        self.assertEqual(root.tag, "wml")

        # WAP 2.0 phone -> XHTML-MP 1.0 valid XML
        status, headers, body = _call_wsgi(
            self.app, "/", accept="application/vnd.wap.xhtml+xml"
        )
        self.assertIn("application/vnd.wap.xhtml+xml", headers["Content-Type"])
        root = _parse_strict_xml(body)
        self.assertTrue(root.tag.endswith("html"))

        # Desktop browser -> HTML
        status, headers, body = _call_wsgi(
            self.app, "/", accept="text/html,application/xhtml+xml"
        )
        self.assertIn("text/html", headers["Content-Type"])

    def test_wml_converts_escapes_dollar_and_paginates(self):
        status, headers, body = _call_wsgi(
            self.app, "/go", query="q=example.com", accept="text/vnd.wap.wml"
        )
        self.assertEqual(status, "200 OK")
        self.assertIn("text/vnd.wap.wml", headers["Content-Type"])
        # Must be valid XML
        _parse_strict_xml(body)
        text = body.decode("utf-8")
        # Dollar signs must be doubled for WML 1.1
        self.assertIn("$$100", text)
        self.assertIn("$$50", text)
        # Pagination Next link present
        m = re.search(r'href="(/p/[0-9a-f]+\?p=2)"', text)
        self.assertIsNotNone(m, f"Expected Next page link in:\n{text}")

        # Follow page 2
        p2_path, p2_q = m.group(1).split("?", 1)
        status2, _, body2 = _call_wsgi(
            self.app, p2_path, query=p2_q, accept="text/vnd.wap.wml"
        )
        self.assertEqual(status2, "200 OK")
        _parse_strict_xml(body2)
        self.assertIn("Prev", body2.decode("utf-8"))

        # Follow shortened link /l/<token>
        lm = re.search(r'href="(/l/[0-9a-f]+)"', text)
        self.assertIsNotNone(lm)
        status3, _, body3 = _call_wsgi(
            self.app, lm.group(1), accept="text/vnd.wap.wml"
        )
        self.assertEqual(status3, "200 OK")
        _parse_strict_xml(body3)
        self.assertIn("Reached page two.", body3.decode("utf-8"))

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

    def test_xhtml_images_and_img_endpoint(self):
        status, _, body = _call_wsgi(
            self.app,
            "/go",
            query="q=example.com&img=1",
            accept="application/vnd.wap.xhtml+xml",
        )
        self.assertEqual(status, "200 OK")
        _parse_strict_xml(body)
        m = re.search(r'src="(/img\?t=[0-9a-f]+&amp;f=gif)"', body.decode("utf-8"))
        self.assertIsNotNone(m)
        img_q = m.group(1).split("?", 1)[1].replace("&amp;", "&")
        istatus, iheaders, ibody = _call_wsgi(self.app, "/img", query=img_q)
        self.assertEqual(istatus, "200 OK")
        self.assertEqual(iheaders["Content-Type"], "image/gif")
        self.assertTrue(ibody.startswith(b"GIF8"))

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
