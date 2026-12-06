"""WSGI entry point for Gunicorn / uWSGI (gunicorn web2wap.wsgi:app)."""

from .app import create_app

app = create_app()
