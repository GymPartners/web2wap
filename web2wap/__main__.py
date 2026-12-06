"""Run web2wap with Python's built-in multi-threaded WSGI server."""

from __future__ import annotations

import socketserver
from wsgiref.simple_server import WSGIRequestHandler, WSGIServer

from .app import create_app
from .config import Config


class ThreadingWSGIServer(socketserver.ThreadingMixIn, WSGIServer):
    daemon_threads = True
    allow_reuse_address = True


class QuietHandler(WSGIRequestHandler):
    def setup(self) -> None:
        self.request.settimeout(15)
        super().setup()

    def log_message(self, format: str, *args) -> None:
        print(f"{self.address_string()} - {format % args}", flush=True)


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
