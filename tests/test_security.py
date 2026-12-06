"""Tests for SSRF protection, DNS pinning, and URL normalization."""

from __future__ import annotations

import socket
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

import requests

from web2wap.security import (
    FetchError,
    check_host_allowed,
    is_public_ip,
    looks_like_url,
    normalize_url,
    safe_fetch,
)


class _FakeResponse:
    def __init__(self, status=200, headers=None, chunks=None, exc_during_iter=None):
        self.status_code = status
        self.headers = headers or {}
        self._chunks = chunks or [b"ok"]
        self._exc_during_iter = exc_during_iter

    def iter_content(self, chunk_size=16384):
        for chunk in self._chunks:
            yield chunk
        if self._exc_during_iter is not None:
            raise self._exc_during_iter

    def close(self):
        pass


class _FakeSession:
    def __init__(self, responses):
        self._responses = list(responses)

    def get(self, url, **kwargs):
        return self._responses.pop(0)


def _public_resolver(host, port, type=socket.SOCK_STREAM):
    if host == "evil-internal.test":
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 0))]
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))]


class SecurityTests(unittest.TestCase):
    def test_looks_like_url(self):
        self.assertTrue(looks_like_url("bbc.co.uk"))
        self.assertTrue(looks_like_url("https://example.com/test"))
        self.assertTrue(looks_like_url("en.wikipedia.org/wiki/WAP"))
        self.assertFalse(looks_like_url("nokia 7110 specs"))
        self.assertFalse(looks_like_url("weather"))

    def test_normalize_url_and_bad_inputs(self):
        self.assertEqual(normalize_url("example.com"), "https://example.com/")
        self.assertEqual(
            normalize_url("http://example.com/a?x=1#frag"),
            "http://example.com/a?x=1",
        )
        for bad in (
            "file:///etc/passwd",
            "ftp://example.com/",
            "javascript:alert(1)",
            "http://user:pass@example.com/",
            "http://@127.0.0.1/",
            "http://127.0.0.1\\evil.com/",
            "http://example.com:99999/",
            "http://example.com:abc/",
            "http://[::1/",
            "http://example.com/\x00bad",
            "",
        ):
            with self.assertRaises(FetchError, msg=f"{bad!r} should raise FetchError"):
                normalize_url(bad)

    def test_is_public_ip(self):
        self.assertTrue(is_public_ip("93.184.216.34"))
        self.assertTrue(is_public_ip("2606:2800:220:1:248:1893:25c8:1946"))
        for private in (
            "127.0.0.1",
            "10.0.0.1",
            "172.16.0.5",
            "192.168.1.228",
            "169.254.169.254",
            "0.0.0.0",
            "::1",
            "::ffff:127.0.0.1",
            "fc00::1",
            "fe80::1",
            "fec0::1",
        ):
            self.assertFalse(is_public_ip(private), f"{private} should be blocked")

    def test_check_host_blocks_private_dns(self):
        with self.assertRaises(FetchError):
            check_host_allowed("localhost")
        with self.assertRaises(FetchError):
            check_host_allowed("192.168.1.1")
        with self.assertRaises(FetchError):
            check_host_allowed("evil-internal.test", resolver=_public_resolver)
        self.assertEqual(
            check_host_allowed("example.com", resolver=_public_resolver),
            ["93.184.216.34"],
        )

    def test_safe_fetch_blocks_redirect_to_private(self):
        sess = _FakeSession(
            [
                _FakeResponse(
                    status=302, headers={"Location": "http://127.0.0.1/admin"}
                )
            ]
        )
        with self.assertRaises(FetchError):
            safe_fetch(
                "https://example.com/",
                session=sess,
                resolver=_public_resolver,
            )

    def test_safe_fetch_enforces_max_bytes(self):
        sess = _FakeSession(
            [_FakeResponse(status=200, chunks=[b"a" * 600, b"b" * 600])]
        )
        with self.assertRaises(FetchError):
            safe_fetch(
                "https://example.com/",
                max_bytes=1000,
                session=sess,
                resolver=_public_resolver,
            )

    def test_safe_fetch_catches_mid_body_stream_error(self):
        sess = _FakeSession(
            [
                _FakeResponse(
                    status=200,
                    headers={"Content-Type": "text/html"},
                    chunks=[b"<html>part"],
                    exc_during_iter=requests.exceptions.ConnectionError("reset"),
                )
            ]
        )
        with self.assertRaises(FetchError):
            safe_fetch(
                "https://example.com/",
                session=sess,
                resolver=_public_resolver,
            )

    def test_safe_fetch_real_http_without_charset_and_mid_body_timeout(self):
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path == "/no-charset":
                    body = f"<html><body><p>Hello no charset host={self.headers.get('Host')}</p></body></html>".encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                elif self.path == "/slow-body":
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html")
                    self.end_headers()
                    self.wfile.write(b"<html><body>start")
                    self.wfile.flush()
                    time.sleep(1.5)
                    try:
                        self.wfile.write(b"end</body></html>")
                    except OSError:
                        pass

            def log_message(self, *args):
                pass

        srv = HTTPServer(("127.0.0.1", 0), Handler)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            res = safe_fetch(
                f"http://127.0.0.1:{port}/no-charset",
                allow_private=True,
                timeout=3,
            )
            self.assertEqual(res.status, 200)
            self.assertEqual(res.content_type, "text/html")
            self.assertEqual(res.encoding, "")
            self.assertIn(b"Hello no charset", res.body)

            # Verify DNS pinning: unresolvable hostname 'pinned.test' connects to
            # the single IP returned by our resolver without a second DNS lookup.
            calls = []

            def one_shot_resolver(host, _port, type=socket.SOCK_STREAM):
                calls.append(host)
                return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 0))]

            res_pin = safe_fetch(
                f"http://pinned.test:{port}/no-charset",
                allow_private=True,
                timeout=3,
                resolver=one_shot_resolver,
            )
            self.assertEqual(res_pin.status, 200)
            self.assertEqual(calls, ["pinned.test"])
            self.assertIn(f"host=pinned.test:{port}".encode(), res_pin.body)

            with self.assertRaises(FetchError):
                safe_fetch(
                    f"http://127.0.0.1:{port}/slow-body",
                    allow_private=True,
                    timeout=1,
                )
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()
