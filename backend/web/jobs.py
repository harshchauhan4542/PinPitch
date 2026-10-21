"""Background search jobs.

JOB_MODE=thread      run in a thread of the web process (local development)
JOB_MODE=cloudtasks  Google Cloud Tasks calls POST /internal/searches/<id>/run (Cloud Run, free tier)
JOB_MODE=worker      `python manage.py worker` polls the database (any VPS)

Every mode runs the same `run(search_id)`, which claims the search atomically, so a search is
never processed twice at the same time. Long searches hand off after JOB_TIME_BUDGET seconds
and continue in a fresh run.
"""
import base64
import json
import logging
import threading
import time
from datetime import timedelta

from sqlalchemy import or_, select, update

from engine import pipeline

from . import workspace as wsmod
from .config import Config
from .database import session_scope, utcnow
from .models import Search, Workspace

log = logging.getLogger("jobs")
STALE_AFTER = timedelta(minutes=5)  # a running search with no heartbeat for this long has died
MAX_ATTEMPTS = 8


def enqueue(search_id, delay_seconds=0):
    mode = Config.JOB_MODE
    if mode == "thread":
        def later():
            if delay_seconds:
                time.sleep(delay_seconds)
            run(search_id)
        threading.Thread(target=later, daemon=True, name=f"search-{search_id}").start()
    elif mode == "cloudtasks":
        _cloud_task(search_id, delay_seconds)
    # worker mode: the worker picks up queued searches by itself


def _cloud_task(search_id, delay_seconds=0):
    import google.auth
    from google.auth.transport.requests import AuthorizedSession

    creds, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    task = {
        "httpRequest": {
            "httpMethod": "POST",
            "url": f"{Config.TASKS_URL}/internal/searches/{search_id}/run",
            "headers": {"Content-Type": "application/json", "X-Task-Secret": Config.TASKS_SECRET},
            "body": base64.b64encode(json.dumps({"id": search_id}).encode()).decode(),
        },
        "dispatchDeadline": f"{min(1800, Config.JOB_TIME_BUDGET + 120)}s",
    }
    if delay_seconds:
        when = utcnow() + timedelta(seconds=delay_seconds)
        task["scheduleTime"] = when.isoformat().replace("+00:00", "Z")
    resp = AuthorizedSession(creds).post(
        f"https://cloudtasks.googleapis.com/v2/{Config.CLOUD_TASKS_QUEUE}/tasks", json={"task": task}, timeout=20)
    if resp.status_code >= 300:
        log.error("cloud task create failed: %s %s", resp.status_code, resp.text[:300])
        raise RuntimeError("Could not start the search. Please try again.")


def _claim(session, search_id):
    """queued -> running, or take over a running search whose worker died. Returns True if claimed."""
    stale = utcnow() - STALE_AFTER
    n = session.execute(
        update(Search)
        .where(Search.id == search_id, Search.attempts < MAX_ATTEMPTS,
               or_(Search.status == "queued",
                   (Search.status == "running") & or_(Search.heartbeat_at.is_(None), Search.heartbeat_at < stale)))
        .values(status="running", heartbeat_at=utcnow(), attempts=Search.attempts + 1)
    ).rowcount
    session.commit()
    return n == 1


def run(search_id):
    """Process one search until it finishes or the time budget is used. Safe to call more than once."""
    with session_scope() as session:
        if not _claim(session, search_id):
            return "skipped"
        search = session.get(Search, search_id)
        ws = session.get(Workspace, search.workspace_id)
        ctx = wsmod.context(session, ws)
        last_check = [0.0, False]

        def cancelled():
            # Read the stop flag at most every 2 seconds so a stop from the browser is seen quickly.
            now = time.monotonic()
            if now - last_check[0] > 2:
                last_check[0] = now
                last_check[1] = ctx.repo.cancel_requested(search_id)
            return last_check[1]

        budget = Config.JOB_TIME_BUDGET if Config.JOB_MODE != "thread" else None
        deadline = time.monotonic() + budget if budget else None
        job = pipeline.Job(ctx, search_id, cancelled=cancelled, deadline=deadline)
        try:
            outcome = pipeline.run_search(job)
        except Exception:
            log.exception("search %s crashed", search_id)
            ctx.repo.update_search(search_id, status="failed", stage="Failed", error="Unexpected error", finished_at=utcnow())
            return "failed"
    log.info("search %s: %s", search_id, outcome)
    if outcome == "continue":
        enqueue(search_id, delay_seconds=2)
    return outcome


def recover_stale():
    """Restart searches whose worker died (closed laptop, redeploy, crash). Returns how many were restarted."""
    stale = utcnow() - STALE_AFTER
    with session_scope() as session:
        ids = session.scalars(select(Search.id).where(
            Search.status.in_(("queued", "running")),
            or_(Search.heartbeat_at.is_(None), Search.heartbeat_at < stale))).all()
        dead = session.execute(
            update(Search).where(Search.id.in_(ids), Search.attempts >= MAX_ATTEMPTS)
            .values(status="failed", stage="Stopped after repeated interruptions", finished_at=utcnow())).rowcount
    for sid in ids:
        enqueue(sid)
    return len(ids) - dead


def worker_loop(poll_seconds=3):
    """Long-running worker for VPS deployments: picks up queued and stale searches."""
    log.info("worker started")
    last_recover = 0.0
    while True:
        if time.monotonic() - last_recover > 60:
            last_recover = time.monotonic()
            try:
                recover_stale_in_worker()
            except Exception:
                log.exception("recover failed")
        with session_scope() as session:
            sid = session.scalar(select(Search.id).where(Search.status == "queued").order_by(Search.id).limit(1))
        if sid:
            run(sid)
        else:
            time.sleep(poll_seconds)


def recover_stale_in_worker():
    """In worker mode a stale running search goes back to queued so the loop picks it up."""
    stale = utcnow() - STALE_AFTER
    with session_scope() as session:
        session.execute(update(Search).where(
            Search.status == "running", or_(Search.heartbeat_at.is_(None), Search.heartbeat_at < stale)
        ).values(status="queued"))
