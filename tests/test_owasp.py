"""OWASP Top 10 (2021) security regression tests for web2wap."""

from __future__ import annotations

import ast
import io
import pathlib
import ssl
import unittest

import requests

from web2wap.__main__ import _LOG_SAFE_RE
from web2wap.app import Web2WapApp
from web2wap.config import Config
from web2wap.security import (
    FetchError,
    FetchResult,
    _PinnedHTTPAdapter,
    is_public_ip,
    normalize_url,
)


def _call_wsgi(
    app,
    path,
    *,
    query="",
    method="GET",
    accept="text/html",
    remote_addr="203.0.113.10",
    extra_env=None,
):
    captured = {}

    def start_response(status, headers):
        captured["status"] = status
        captured["headers"] = dict(headers)

    environ = {
        "REQUEST_METHOD": method,
        "PATH_INFO": path,
        "QUERY_STRING": query,
        "HTTP_ACCEPT": accept,
        "REMOTE_ADDR": remote_addr,
        "CONTENT_LENGTH": "0",
        "wsgi.input": io.BytesIO(b""),
    }
    if extra_env:
        environ.update(extra_env)
    chunks = list(app(environ, start_response))
    return captured["status"], captured["headers"], b"".join(chunks)


class OwaspTests(unittest.TestCase):
    # A01: Broken Access Control — port allowlist & HTTP method restriction
    def test_a01_non_standard_ports_blocked_by_default(self):
        self.assertEqual(normalize_url("http://example.com:80/"), "http://example.com:80/")
        self.assertEqual(normalize_url("https://example.com:443/"), "https://example.com:443/")
        for port in (22, 25, 3306, 6379, 8080, 9200):
            with self.assertRaises(FetchError):
                normalize_url(f"http://example.com:{port}/")

    def test_a01_disallowed_http_methods_return_405_and_head_empty(self):
        app = Web2WapApp()
        for bad_method in ("PUT", "DELETE", "PATCH", "TRACE"):
            status, headers, _ = _call_wsgi(app, "/", method=bad_method)
            self.assertEqual(status, "405 Method Not Allowed")
            self.assertIn("GET", headers["Allow"])

        status, headers, body = _call_wsgi(app, "/health", method="HEAD")
        self.assertEqual(status, "200 OK")
        self.assertEqual(body, b"")
        self.assertGreater(int(headers["Content-Length"]), 0)

    # A02: Cryptographic Failures — TLS 1.2+ and private cache-control
    def test_a02_pinned_adapter_enforces_tls12_and_cert_verification(self):
        adapter = _PinnedHTTPAdapter(pinned_ip="93.184.216.34", orig_host="example.com")
        req = requests.Request("GET", "https://example.com/").prepare()
        pool = adapter.get_connection_with_tls_context(req, verify=True)
        self.assertEqual(pool.host, "93.184.216.34")
        self.assertEqual(pool.cert_reqs, "CERT_REQUIRED")
        self.assertEqual(pool.assert_hostname, "example.com")
        self.assertEqual(pool.conn_kw.get("server_hostname"), "example.com")
        self.assertEqual(pool.ssl_minimum_version, ssl.TLSVersion.TLSv1_2)
        self.assertEqual(
            pool.conn_kw["ssl_context"].minimum_version, ssl.TLSVersion.TLSv1_2
        )

    def test_a02_no_store_cache_and_no_cookies(self):
        app = Web2WapApp()
        _, headers, _ = _call_wsgi(app, "/")
        self.assertIn("no-store", headers["Cache-Control"])
        self.assertNotIn("Set-Cookie", headers)

    # A04: Insecure Design — rate limiting without header spoofing
    def test_a04_rate_limiting_and_untrusted_proxy_header(self):
        def ok_fetch(url, **kwargs):
            return FetchResult(url, 200, "text/html", b"<p>ok</p>", "utf-8")

        app = Web2WapApp(
            config=Config(rate_limit_per_min=2, trust_proxy_headers=False),
            fetcher=ok_fetch,
        )
        for i in range(2):
            status, _, _ = _call_wsgi(
                app,
                "/go",
                query="q=example.com",
                remote_addr="198.51.100.5",
                extra_env={"HTTP_X_REAL_IP": f"1.2.3.{i}"},  # spoof attempt
            )
            self.assertEqual(status, "200 OK")

        status3, headers3, _ = _call_wsgi(
            app,
            "/go",
            query="q=example.com",
            remote_addr="198.51.100.5",
            extra_env={"HTTP_X_REAL_IP": "9.9.9.9"},
        )
        self.assertEqual(status3, "429 Too Many Requests")
        self.assertEqual(headers3["Retry-After"], "60")

    # A05: Security Misconfiguration — defense-in-depth headers & safe 500
    def test_a05_security_headers_and_no_traceback_leak(self):
        def boom_fetch(url, **kwargs):
            raise RuntimeError("/secret/internal/path.py leaked")

        app = Web2WapApp(fetcher=boom_fetch)
        status, headers, body = _call_wsgi(
            app, "/go", query="q=example.com", accept="text/html"
        )
        self.assertEqual(status, "500 Internal Server Error")
        self.assertNotIn(b"/secret/internal", body)
        self.assertIn(b"Internal server error.", body)
        self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(headers["X-Frame-Options"], "DENY")
        self.assertEqual(headers["Referrer-Policy"], "no-referrer")
        self.assertEqual(headers["Cross-Origin-Resource-Policy"], "same-origin")
        self.assertIn("camera=()", headers["Permissions-Policy"])

    # A08: Integrity — static AST audit confirms zero dangerous dynamic calls
    def test_a08_no_dangerous_imports_or_eval_calls(self):
        pkg_dir = pathlib.Path(__file__).resolve().parent.parent / "web2wap"
        forbidden_imports = {"subprocess", "pickle", "marshal", "shelve", "ctypes"}
        forbidden_calls = {"eval", "exec", "__import__", "system", "popen"}
        for py in sorted(pkg_dir.glob("*.py")):
            tree = ast.parse(py.read_text(encoding="utf-8"), filename=str(py))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        self.assertNotIn(alias.name.split(".")[0], forbidden_imports)
                elif isinstance(node, ast.ImportFrom) and node.module:
                    self.assertNotIn(node.module.split(".")[0], forbidden_imports)
                elif isinstance(node, ast.Call):
                    name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
                    self.assertNotIn(name, forbidden_calls, f"Forbidden call in {py}")

    # A09: Logging — control chars stripped to prevent log/CRLF injection
    def test_a09_log_sanitizer_strips_crlf_and_ansi(self):
        raw = "GET /go?q=a\r\nFAKE LOG\x1b[31mred HTTP/1.1"
        cleaned = _LOG_SAFE_RE.sub(" ", raw)
        self.assertNotIn("\r", cleaned)
        self.assertNotIn("\n", cleaned)
        self.assertNotIn("\x1b", cleaned)

    # A10: SSRF — special IPv4/IPv6 ranges blocked
    def test_a10_special_and_deprecated_ranges_blocked(self):
        for ip in (
            "127.0.0.1",
            "10.0.0.1",
            "100.64.0.1",
            "169.254.169.254",
            "192.88.99.1",
            "192.168.1.1",
            "fec0::1",
            "fe80::1",
            "fc00::1",
            "::ffff:127.0.0.1",
        ):
            self.assertFalse(is_public_ip(ip), f"{ip} must be blocked")


if __name__ == "__main__":
    unittest.main()
