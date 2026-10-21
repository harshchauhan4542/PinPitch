"""Flask application factory."""
import json
import logging
import secrets
import sys
import time
import uuid
from datetime import timedelta
from pathlib import Path

from flask import Flask, g, jsonify, render_template, request
from werkzeug.exceptions import HTTPException
from werkzeug.middleware.proxy_fix import ProxyFix

from .config import ROOT, Config

VERSION = "2.0.0"


class JsonFormatter(logging.Formatter):
    """One JSON object per line: Cloud Run, Render and most log tools parse it automatically."""

    def format(self, record):
        out = {"severity": record.levelname, "logger": record.name, "message": record.getMessage(),
               "time": self.formatTime(record, "%Y-%m-%dT%H:%M:%S")}
        rid = getattr(record, "request_id", None)
        if rid:
            out["request_id"] = rid
        if record.exc_info:
            out["exception"] = self.formatException(record.exc_info)
        return json.dumps(out, ensure_ascii=False)


def setup_logging():
    root = logging.getLogger()
    if getattr(root, "_configured", False):
        return
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter() if Config.IS_PROD else logging.Formatter("%(levelname)s %(name)s: %(message)s"))
    root.handlers = [handler]
    root.setLevel(Config.LOG_LEVEL)
    logging.getLogger("werkzeug").setLevel(logging.WARNING)
    root._configured = True


def _secret_key():
    if Config.SECRET_KEY:
        return Config.SECRET_KEY
    # Development only: keep sessions across restarts with a key stored on disk.
    path = ROOT / "data" / "dev_secret_key"
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.write_text(secrets.token_hex(32), encoding="utf-8")
    return path.read_text(encoding="utf-8").strip()


def create_app(testing=False):
    Config.validate()
    setup_logging()
    base = Path(__file__).resolve().parent
    app = Flask(__name__, static_folder=str(base / "static"), template_folder=str(base / "templates"))
    app.secret_key = _secret_key()
    app.config.update(
        TESTING=testing,
        SESSION_COOKIE_NAME="oe_session",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=Config.IS_PROD,
        PERMANENT_SESSION_LIFETIME=timedelta(days=30),
        MAX_CONTENT_LENGTH=2 * 1024 * 1024,
        SEND_FILE_MAX_AGE_DEFAULT=3600,
    )
    if Config.TRUST_PROXY:
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

    from . import billing, security
    from .database import create_all, db
    from .views import account, admin, api, auth, internal, site

    from .views import google_auth
    for bp in (site.bp, auth.bp, google_auth.bp, api.bp, account.bp, billing.bp, internal.bp, admin.bp):
        app.register_blueprint(bp)

    app.jinja_env.globals.update(csrf_token=security.csrf_token, version=VERSION, config=Config)
    log = logging.getLogger("http")

    @app.before_request
    def before():
        g.request_id = request.headers.get("X-Cloud-Trace-Context", "").split("/")[0] or uuid.uuid4().hex[:12]
        g.started = time.monotonic()
        return security.check_csrf()

    @app.after_request
    def after(resp):
        security.security_headers(resp)
        if request.path.startswith(("/api/", "/billing/", "/internal/")) or resp.status_code >= 500:
            log.info("%s %s %s %.0fms", request.method, request.path, resp.status_code,
                     (time.monotonic() - g.get("started", time.monotonic())) * 1000,
                     extra={"request_id": g.get("request_id")})
        return resp

    @app.teardown_appcontext
    def remove_session(exc=None):
        db.remove()

    @app.errorhandler(HTTPException)
    def http_error(e):
        if request.path.startswith(("/api/", "/billing/", "/internal/")):
            return jsonify({"error": e.description if e.code != 404 else "Not found."}), e.code
        return render_template("site/error.html", code=e.code, message=e.description), e.code

    @app.errorhandler(Exception)
    def server_error(e):
        db.rollback()
        logging.getLogger("app").exception("unhandled error", extra={"request_id": g.get("request_id")})
        msg = f"Something went wrong on our side. Reference: {g.get('request_id', '')}"
        if request.path.startswith(("/api/", "/billing/", "/internal/")):
            return jsonify({"error": msg}), 500
        return render_template("site/error.html", code=500, message=msg), 500

    if testing:
        create_all()  # tests start from an empty database; real databases use migrations (manage.py migrate)
    if Config.JOB_MODE == "thread" and not testing:
        from . import jobs
        import threading
        threading.Timer(3, jobs.recover_stale).start()
    return app
