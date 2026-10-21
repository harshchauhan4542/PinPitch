"""WSGI entry point for gunicorn: `gunicorn wsgi:app`."""
from web import create_app

app = create_app()
