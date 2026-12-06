"""Run web2wap with Python's built-in multi-threaded WSGI server."""

from __future__ import annotations

import re
import socketserver
from wsgiref.simple_server import WSGIRequestHandler, WSGIServer

from .app import create_app
from .config import Config

_LOG_SAFE_RE = re.compile(r"[\x00-\x1f\x7f]")


class ThreadingWSGIServer(socketserver.ThreadingMixIn, WSGIServer):
    daemon_threads = True
    allow_reuse_address = True


class QuietHandler(WSGIRequestHandler):
    def setup(self) -> None:
        self.request.settimeout(15)
        super().setup()

    def log_message(self, format: str, *args) -> None:
        # Strip control characters to prevent log/CRLF injection (OWASP A09)
        msg = _LOG_SAFE_RE.sub(" ", format % args)[:240]
        print(f"{self.address_string()} - {msg}", flush=True)


def main() -> None:
    cfg = Config.from_env()
    app = create_app(cfg)
    with ThreadingWSGIServer((cfg.host, cfg.port), QuietHandler) as httpd:
        httpd.set_app(app)
        print(
            f"web2wap listening on http://{cfg.host}:{cfg.port}/ "
            f"(preview WML at /?fmt=wml, XHTML-MP at /?fmt=xhtml)",
            flush=True,
        )
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
