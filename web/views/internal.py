"""Endpoints for infrastructure, not people: Cloud Tasks job runner and health checks."""
import hmac

from flask import Blueprint, abort, jsonify, request
from sqlalchemy import text

from .. import jobs
from ..config import Config
from ..database import db

bp = Blueprint("internal", __name__)


def _authorised():
    sent = request.headers.get("X-Task-Secret", "")
    return bool(Config.TASKS_SECRET) and hmac.compare_digest(sent, Config.TASKS_SECRET)


@bp.post("/internal/searches/<int:search_id>/run")
def run_search(search_id):
    if not _authorised():
        abort(404)
    outcome = jobs.run(search_id)
    return jsonify({"outcome": outcome})  # always 200, so Cloud Tasks doesn't retry a finished search


@bp.post("/internal/recover")
def recover():
    """Call from Cloud Scheduler every 10 minutes to restart searches interrupted by a redeploy."""
    if not _authorised():
        abort(404)
    from ..security import cleanup_rate_limits
    cleanup_rate_limits()
    return jsonify({"restarted": jobs.recover_stale()})


@bp.get("/healthz")
def healthz():
    try:
        db.execute(text("SELECT 1"))
    except Exception:
        return jsonify({"ok": False}), 503
    return jsonify({"ok": True})
