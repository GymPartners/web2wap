"""Tests for SSRF protection and URL normalization."""

from __future__ import annotations

import socket
import unittest

from web2wap.security import (
    FetchError,
    check_host_allowed,
    is_public_ip,
    looks_like_url,
    normalize_url,
    safe_fetch,
)


class _FakeResponse:
    def __init__(self, status=200, headers=None, chunks=None):
        self.status_code = status
        self.headers = headers or {}
        self._chunks = chunks or [b"ok"]
        self.apparent_encoding = "utf-8"

    def iter_content(self, chunk_size=16384):
        yield from self._chunks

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

    def test_normalize_url(self):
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
            "",
        ):
            with self.assertRaises(FetchError):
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
        ):
            self.assertFalse(is_public_ip(private), f"{private} should be blocked")

    def test_check_host_blocks_private_dns(self):
        with self.assertRaises(FetchError):
            check_host_allowed("localhost")
        with self.assertRaises(FetchError):
            check_host_allowed("192.168.1.1")
        with self.assertRaises(FetchError):
            check_host_allowed("evil-internal.test", resolver=_public_resolver)
        check_host_allowed("example.com", resolver=_public_resolver)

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


if __name__ == "__main__":
    unittest.main()
