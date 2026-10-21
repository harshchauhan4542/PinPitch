"""Web dashboard. Runs on your computer; can be opened on your phone when a password is set."""
import tempfile
import zipfile
from datetime import datetime, timedelta
from pathlib import Path

from flask import Flask, jsonify, request, send_file, send_from_directory, session

from engine import auth, db, drafter, export, geocode, phone, pipeline, scoring
from engine import settings as cfg

VERSION = "1.1.0"
STATIC = Path(__file__).resolve().parent / "static"
app = Flask(__name__, static_folder=str(STATIC), static_url_path="/static")
app.secret_key = auth.secret_key()
app.permanent_session_lifetime = timedelta(days=30)
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax", MAX_CONTENT_LENGTH=200 * 1024 * 1024)

OPEN_PATHS = {"/api/auth/state", "/api/auth/login"}


@app.before_request
def require_login():
    if not request.path.startswith("/api/") or request.path in OPEN_PATHS:
        return None
    if auth.enabled() and not session.get("ok"):
        return jsonify({"error": "Locked. Enter your password.", "locked": True}), 401
    return None


def fail(message, code=400):
    return jsonify({"error": message}), code


def decorate(lead, s=None):
    """Add values the browser needs: WhatsApp links, priority label, follow-up timing."""
    if lead is None:
        return None
    s = s or cfg.load()
    style = s.get("link_style", "web")
    lead["priority_label"] = scoring.label(lead.get("priority") or 0)
    lead["short_name"] = drafter.short_name(lead.get("name"))
    digits = lead.get("phone_digits") or ""
    lead["wa_link"] = phone.whatsapp_link(digits, lead.get("message", ""), style) if digits else ""
    if lead.get("status") == "sent" and not lead.get("followup_message"):
        lead["followup_message"] = drafter.followup_message(lead, s)
    lead["wa_followup_link"] = (
        phone.whatsapp_link(digits, lead.get("followup_message", ""), style) if digits and lead.get("followup_message") else ""
    )
    if lead.get("sent_at"):
        days = (datetime.now() - datetime.fromisoformat(lead["sent_at"])).days
        lead["days_since_sent"] = days
        lead["followup_due"] = lead["status"] == "sent" and days >= int(s.get("followup_after_days", 4))
    return lead


@app.after_request
def no_cache(resp):
    if request.path.startswith("/api/"):
        resp.headers["Cache-Control"] = "no-store"
    return resp


@app.get("/")
def index():
    return send_from_directory(STATIC, "index.html")


# ---------- password lock ----------

@app.get("/api/auth/state")
def auth_state():
    return jsonify({"enabled": auth.enabled(), "unlocked": (not auth.enabled()) or bool(session.get("ok")),
                    "version": VERSION})


@app.post("/api/auth/login")
def auth_login():
    if auth.check((request.get_json(force=True) or {}).get("password")):
        session.permanent = True
        session["ok"] = True
        return jsonify({"ok": True})
    return fail("Wrong password.", 401)


@app.post("/api/auth/logout")
def auth_logout():
    session.clear()
    return jsonify({"ok": True})


@app.post("/api/auth/password")
def auth_password():
    body = request.get_json(force=True) or {}
    if auth.enabled() and not auth.check(body.get("current")):
        return fail("Your current password is wrong.", 403)
    try:
        auth.set_password(body.get("new") or "")
    except ValueError as e:
        return fail(str(e))
    session["ok"] = True
    return jsonify({"enabled": auth.enabled()})


# ---------- place lookup (free, OpenStreetMap) ----------

@app.get("/api/geocode")
def geocode_search():
    q = (request.args.get("q") or "").strip()
    if len(q) < 2:
        return jsonify({"results": []})
    near = None
    if request.args.get("lat") and request.args.get("lng"):
        near = (float(request.args["lat"]), float(request.args["lng"]))
    try:
        return jsonify({"results": geocode.search(q, near)})
    except geocode.GeocodeError as e:
        return fail(str(e), 502)


@app.get("/api/reverse")
def geocode_reverse():
    try:
        return jsonify(geocode.reverse(float(request.args["lat"]), float(request.args["lng"])))
    except (KeyError, ValueError):
        return fail("Missing map position.")
    except geocode.GeocodeError as e:
        return fail(str(e), 502)


# ---------- overview ----------

@app.get("/api/status")
def status():
    s = cfg.load()
    job = pipeline.active_job()
    hour = datetime.now().hour
    start, end = s.get("business_hours", [10, 19])
    return jsonify({
        "keys": cfg.key_status(),
        "profile_ready": bool(s.get("my_name")),
        "counts": db.counts(),
        "usage": db.usage_summary(),
        "limits": {"monthly_places_cap": s["monthly_places_cap"], "daily_send_target": s["daily_send_target"]},
        "sent_today": db.sent_today(),
        "followups_due": len(db.followups_due(int(s.get("followup_after_days", 4)))),
        "queue_size": len(db.queue()),
        "active_search": job.search_id if job else None,
        "business_hours": {"open": start <= hour < end, "start": start, "end": end},
        "history": db.sent_by_day(14),
        "searches": len(db.list_searches(1)),
        "locked": auth.enabled(),
        "version": VERSION,
    })


# ---------- settings and keys ----------

@app.get("/api/settings")
def get_settings():
    return jsonify({"settings": cfg.load(), "keys": cfg.key_status()})


@app.post("/api/settings")
def post_settings():
    return jsonify({"settings": cfg.save(request.get_json(force=True) or {}), "keys": cfg.key_status()})


@app.post("/api/keys")
def post_keys():
    body = request.get_json(force=True) or {}
    for name in cfg.KEY_NAMES:
        value = (body.get(name) or "").strip()
        if value:
            cfg.set_api_key(name, value)
    return jsonify({"keys": cfg.key_status()})


@app.post("/api/test/gemini")
def test_gemini():
    try:
        models = drafter.list_models()
    except Exception as e:
        return fail(f"Gemini key check failed: {e}")
    return jsonify({"ok": True, "models": models})


# ---------- searches ----------

@app.post("/api/searches")
def create_search():
    body = request.get_json(force=True) or {}
    category = (body.get("category") or "").strip()
    areas = body.get("areas") or []
    if isinstance(areas, str):
        areas = [a.strip() for a in areas.split(";")]
    areas = [a for a in areas if a]
    try:
        wanted = max(1, min(200, int(body.get("wanted") or 20)))
    except ValueError:
        return fail("Number of businesses must be a number.")
    if not category:
        return fail("Type the kind of business to find, for example 'dentists'.")
    if not cfg.get_key("GOOGLE_PLACES_KEY"):
        return fail("Add your Google Places key in Settings before searching.")
    center, radius = None, None
    if body.get("lat") is not None and body.get("lng") is not None:
        try:
            center = (float(body["lat"]), float(body["lng"]))
            radius = max(0.2, min(50.0, float(body.get("radius_km") or 2)))
        except (TypeError, ValueError):
            return fail("The map position looks wrong. Pick the spot again.")
    elif not areas:
        return fail("Type a location, for example Kolkata.")
    pincode = "".join(ch for ch in str(body.get("pincode") or "") if ch.isdigit())[:6]
    label = (body.get("place_label") or "").strip()
    if center and label and not areas:
        areas = [label]
    try:
        search_id = pipeline.start_search(category, areas, wanted, center, radius, pincode, label)
    except pipeline.BusyError as e:
        return fail(str(e), 409)
    return jsonify({"id": search_id})


@app.get("/api/searches")
def list_searches():
    return jsonify({"searches": db.list_searches(), "active": getattr(pipeline.active_job(), "search_id", None)})


@app.get("/api/searches/<int:search_id>")
def get_search(search_id):
    s = db.get_search(search_id)
    return jsonify(s) if s else fail("Search not found.", 404)


@app.get("/api/history")
def history():
    stats = db.search_stats()
    out = []
    for s in db.list_searches(500):
        st = stats.get(s["id"], {})
        s.pop("log", None)
        s.update({k: int(st.get(k) or 0) for k in ("total", "contacted", "replied", "won", "declined", "no_site")})
        out.append(s)
    return jsonify({"searches": out})


@app.delete("/api/searches/<int:search_id>")
def delete_search(search_id):
    if getattr(pipeline.active_job(), "search_id", None) == search_id:
        return fail("Stop the search before deleting it.", 409)
    db.delete_search(search_id, with_leads=request.args.get("leads") == "1")
    return jsonify({"deleted": True})


@app.post("/api/searches/cancel")
def cancel_search():
    return jsonify({"cancelled": pipeline.cancel_active()})


@app.post("/api/searches/preview")
def preview_queries():
    body = request.get_json(force=True) or {}
    areas = body.get("areas") or []
    if isinstance(areas, str):
        areas = [a.strip() for a in areas.split(";")]
    return jsonify({"queries": pipeline.build_queries(body.get("category") or "", areas)})


# ---------- leads ----------

@app.get("/api/leads")
def list_leads():
    s = cfg.load()
    a = request.args
    leads = db.list_leads(status=a.get("status"), site_type=a.get("type"), q=a.get("q"),
                          search_id=a.get("search"), sort=a.get("sort", "priority"))
    return jsonify({"leads": [decorate(l, s) for l in leads]})


@app.get("/api/leads/<int:lead_id>")
def get_lead(lead_id):
    lead = db.get_lead(lead_id)
    return jsonify(decorate(lead)) if lead else fail("Lead not found.", 404)


@app.patch("/api/leads/<int:lead_id>")
def patch_lead(lead_id):
    body = request.get_json(force=True) or {}
    fields = {k: body[k] for k in ("message", "followup_message", "notes", "reply_text") if k in body}
    if "message" in fields:
        fields["message_source"] = "edited"
    return jsonify(decorate(db.update_lead(lead_id, **fields)))


@app.delete("/api/leads/<int:lead_id>")
def delete_lead(lead_id):
    db.delete_lead(lead_id)
    return jsonify({"deleted": True})


@app.post("/api/leads/<int:lead_id>/redraft")
def redraft(lead_id):
    lead, err = pipeline.redraft(lead_id)
    out = decorate(lead)
    out["warning"] = err
    return jsonify(out)


@app.post("/api/leads/<int:lead_id>/reaudit")
def reaudit(lead_id):
    return jsonify(decorate(pipeline.reaudit(lead_id)))


TRANSITIONS = {
    "sent": {"status": "sent", "stamp": "sent_at", "event": "sent"},
    "followed_up": {"status": "followed_up", "stamp": "followup_at", "event": "followed_up"},
    "replied": {"status": "replied", "stamp": "replied_at", "event": "replied"},
    "won": {"status": "won", "event": "won"},
    "no": {"status": "no", "event": "no"},
    "skipped": {"status": "skipped", "event": "skipped"},
    "new": {"status": "new"},
}


@app.post("/api/leads/<int:lead_id>/mark")
def mark(lead_id):
    action = (request.get_json(force=True) or {}).get("action")
    t = TRANSITIONS.get(action)
    lead = db.get_lead(lead_id)
    if not t or not lead:
        return fail("Unknown action or lead.")
    fields = {"status": t["status"]}
    if t.get("stamp"):
        fields[t["stamp"]] = db.now()
    if action == "new":
        # Undo: put it back in the queue and forget today's send.
        fields.update(sent_at=None, followup_at=None, replied_at=None)
        db.remove_last_event(lead_id, "sent")
        db.remove_dnc(lead.get("phone_digits"))
    if action == "no":
        db.add_dnc(lead.get("phone_digits"), lead.get("name"))
    if t.get("event"):
        db.add_event(lead_id, t["event"])
    return jsonify(decorate(db.update_lead(lead_id, **fields)))


# ---------- sending ----------

@app.get("/api/queue")
def queue():
    s = cfg.load()
    return jsonify({
        "queue": [decorate(l, s) for l in db.queue()],
        "followups": [decorate(l, s) for l in db.followups_due(int(s.get("followup_after_days", 4)))],
        "sent_today": db.sent_today(),
        "target": s.get("daily_send_target", 15),
    })


# ---------- export ----------

@app.get("/api/export")
def export_xlsx():
    a = request.args
    s = cfg.load()
    leads = db.list_leads(status=a.get("status"), site_type=a.get("type"), q=a.get("q"),
                          search_id=a.get("search"), sort=a.get("sort", "priority"))
    path = export.export(leads, link_style=s.get("link_style", "web"))
    return send_file(path, as_attachment=True, download_name=path.name)


# ---------- backup ----------

@app.get("/api/backup")
def backup():
    tmp = Path(tempfile.mkdtemp())
    db_copy = tmp / "outreach.db"
    db.backup_to(db_copy)
    zpath = tmp / f"outreach-backup-{datetime.now():%Y%m%d-%H%M}.zip"
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
        z.write(db_copy, "outreach.db")
        if cfg.SETTINGS_PATH.exists():
            z.write(cfg.SETTINGS_PATH, "settings.json")
    return send_file(zpath, as_attachment=True, download_name=zpath.name)


@app.post("/api/restore")
def restore():
    f = request.files.get("file")
    if not f:
        return fail("Choose a backup file first.")
    if pipeline.active_job():
        return fail("Stop the running search before restoring.", 409)
    tmp = Path(tempfile.mkdtemp())
    zpath = tmp / "backup.zip"
    f.save(zpath)
    try:
        with zipfile.ZipFile(zpath) as z:
            names = z.namelist()
            if "outreach.db" not in names:
                return fail("This file is not an Outreach Engine backup.")
            z.extract("outreach.db", tmp)
            if "settings.json" in names:
                z.extract("settings.json", tmp)
        db.restore_from(tmp / "outreach.db")
        if (tmp / "settings.json").exists():
            cfg.SETTINGS_PATH.write_text((tmp / "settings.json").read_text(encoding="utf-8"), encoding="utf-8")
    except (zipfile.BadZipFile, ValueError) as e:
        return fail("This file is not a valid Outreach Engine backup." if isinstance(e, zipfile.BadZipFile) else str(e))
    return jsonify({"restored": True, "counts": db.counts()})


def create_app():
    db.init()
    db.mark_stale_searches()
    return app
