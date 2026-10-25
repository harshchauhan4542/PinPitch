"""JSON API for the dashboard. Every route runs inside the signed-in user's current workspace."""
from datetime import datetime, timezone

from flask import Blueprint, Response, jsonify, request
from sqlalchemy import func, select

from engine import drafter, export, geocode, phone, pipeline, scoring

from .. import jobs, plans
from .. import workspace as wsmod
from ..config import Config
from ..database import db
from ..models import Search
from ..repo import LEAD_EDITABLE, WorkspaceRepo, local_now
from ..security import client_ip, current_user, current_workspace, is_admin, limited, workspace_required

bp = Blueprint("api", __name__, url_prefix="/api")


def fail(message, code=400, **extra):
    return jsonify({"error": message, **extra}), code


def ctx_repo():
    ws, _ = current_workspace()
    return WorkspaceRepo(db, ws)


def decorate(lead, s):
    """Add values the browser needs: WhatsApp links, priority label, follow-up timing."""
    if lead is None:
        return None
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
        sent = datetime.fromisoformat(lead["sent_at"].replace("Z", "+00:00"))
        days = (datetime.now(timezone.utc) - sent).days
        lead["days_since_sent"] = days
        lead["followup_due"] = lead["status"] == "sent" and days >= int(s.get("followup_after_days", 4))
    lead.pop("workspace_id", None)
    return lead


@bp.after_request
def no_store(resp):
    resp.headers["Cache-Control"] = "no-store"
    return resp


# ---------- account bootstrap ----------

@bp.get("/me")
@workspace_required
def me():
    user = current_user()
    ws, role = current_workspace()
    repo = WorkspaceRepo(db, ws)
    from ..models import Membership, Workspace
    spaces = db.execute(select(Workspace.id, Workspace.name, Membership.role).join(
        Membership, Membership.workspace_id == Workspace.id).where(Membership.user_id == user.id)).all()
    return jsonify({
        "user": {"id": user.id, "name": user.name, "email": user.email, "verified": user.email_verified_at is not None,
                 "admin": is_admin(user), "has_password": user.has_password, "google": bool(user.google_sub)},
        "workspace": {"id": ws.id, "name": ws.name, "role": role, "onboarded": ws.onboarded},
        "workspaces": [{"id": i, "name": n, "role": r} for i, n, r in spaces],
        "plan": plans.as_dict(repo.plan),
        "usage": repo.usage_summary(),
        "map": {"tiles": Config.MAP_TILE_URL, "attribution": Config.MAP_ATTRIBUTION},
        "brand": Config.BRAND,
        "contact": Config.CONTACT_EMAIL,
        "needs_verification": Config.REQUIRE_EMAIL_VERIFICATION and user.email_verified_at is None,
    })


@bp.get("/status")
@workspace_required
def status():
    ws, _ = current_workspace()
    repo = WorkspaceRepo(db, ws)
    s = wsmod.load(ws)
    hour = local_now().hour
    start, end = s.get("business_hours", [10, 19])
    active = repo.active_searches()
    _revive_stale(active)
    return jsonify({
        "profile_ready": bool(s.get("my_name")),
        "counts": repo.counts(),
        "totals": repo.totals(),
        "usage": repo.usage_summary(),
        "plan": plans.as_dict(repo.plan),
        "limits": {"daily_send_target": s["daily_send_target"]},
        "sent_today": repo.sent_today(),
        "followups_due": len(repo.followups_due(int(s.get("followup_after_days", 4)))),
        "queue_size": len(repo.queue()),
        "active_search": active[0]["id"] if active else None,
        "business_hours": {"open": start <= hour < end, "start": start, "end": end},
        "history": repo.sent_by_day(14),
        "searches": db.scalar(select(func.count()).select_from(Search).where(Search.workspace_id == ws.id)),
    })


def _revive_stale(active):
    """A search whose worker died (redeploy, crash) is restarted when its owner next looks at it."""
    now = datetime.now(timezone.utc)
    for a in active:
        hb = a.get("heartbeat_at") or a.get("created_at")
        if hb and (now - datetime.fromisoformat(hb.replace("Z", "+00:00"))).total_seconds() > jobs.STALE_AFTER.total_seconds():
            try:
                jobs.enqueue(a["id"])
            except RuntimeError:
                pass


# ---------- settings ----------

@bp.get("/settings")
@workspace_required
def get_settings():
    ws, _ = current_workspace()
    return jsonify({"settings": wsmod.load(ws), "languages": list(plans.for_workspace(ws).languages)})


@bp.post("/settings")
@workspace_required
def post_settings():
    ws, _ = current_workspace()
    old_link = wsmod.load(ws)["portfolio_link"]
    try:
        saved = wsmod.save(db, ws, request.get_json(silent=True) or {})
    except wsmod.SettingsError as e:
        return fail(str(e))
    updated = 0
    if saved["portfolio_link"] != old_link:
        updated = WorkspaceRepo(db, ws).relink_unsent(old_link, saved["portfolio_link"])
    return jsonify({"settings": saved, "messages_updated": updated})


@bp.post("/onboarding/done")
@workspace_required
def onboarding_done():
    ws, _ = current_workspace()
    ws.onboarded = True
    db.commit()
    return jsonify({"ok": True})


# ---------- place lookup (free, OpenStreetMap) ----------

@bp.get("/geocode")
@workspace_required
def geocode_search():
    if limited(f"geo:{current_user().id}", 60, 60):
        return fail("Too many lookups. Wait a minute.", 429)
    q = (request.args.get("q") or "").strip()[:120]
    if len(q) < 2:
        return jsonify({"results": []})
    near = None
    try:
        if request.args.get("lat") and request.args.get("lng"):
            near = (float(request.args["lat"]), float(request.args["lng"]))
        return jsonify({"results": geocode.search(q, near)})
    except ValueError:
        return fail("Bad map position.")
    except geocode.GeocodeError as e:
        return fail(str(e), 502)


@bp.get("/reverse")
@workspace_required
def geocode_reverse():
    if limited(f"geo:{current_user().id}", 60, 60):
        return fail("Too many lookups. Wait a minute.", 429)
    try:
        return jsonify(geocode.reverse(float(request.args["lat"]), float(request.args["lng"])))
    except (KeyError, ValueError):
        return fail("Missing map position.")
    except geocode.GeocodeError as e:
        return fail(str(e), 502)


# ---------- searches ----------

@bp.post("/searches")
@workspace_required
def create_search():
    user = current_user()
    ws, _ = current_workspace()
    repo = WorkspaceRepo(db, ws)
    plan = repo.plan
    if Config.REQUIRE_EMAIL_VERIFICATION and not user.email_verified_at:
        return fail("Confirm your email first. We sent you a link when you signed up.", 403, verify=True)
    if limited(f"search:{ws.id}", 30, 3600) or limited(f"search-ip:{client_ip()}", 60, 3600):
        return fail("That's a lot of searches in a short time. Try again in a while.", 429)
    body = request.get_json(silent=True) or {}
    category = " ".join(str(body.get("category") or "").split())[:120]
    areas = body.get("areas") or []
    if isinstance(areas, str):
        areas = [a.strip() for a in areas.split(";")]
    areas = [" ".join(str(a).split())[:150] for a in areas if a and str(a).strip()][:5]
    try:
        wanted = max(1, int(body.get("wanted") or 20))
    except (TypeError, ValueError):
        return fail("Number of businesses must be a number.")
    if not category:
        return fail("Type the kind of business to find, for example 'dentists'.")
    if not Config.GOOGLE_PLACES_KEY:
        return fail("Business search isn't configured on the server yet.", 503)
    center, radius = None, None
    if body.get("lat") is not None and body.get("lng") is not None:
        try:
            center = (float(body["lat"]), float(body["lng"]))
            radius = max(0.2, min(25.0, float(body.get("radius_km") or 2)))
        except (TypeError, ValueError):
            return fail("The map position looks wrong. Pick the spot again.")
        if not (-90 <= center[0] <= 90 and -180 <= center[1] <= 180):
            return fail("The map position looks wrong. Pick the spot again.")
    elif not areas:
        return fail("Type a location, for example Kolkata.")

    remaining = repo.leads_remaining()
    if remaining <= 0:
        return fail(f"You've used all {plan.leads} new leads on the {plan.name} plan this month. "
                    f"They reset on {repo.usage_summary()['resets_on']}.", 402, upgrade=True)
    if len(repo.active_searches()) >= plan.concurrent_searches:
        return fail("A search is already running. Wait for it to finish or stop it."
                    , 409)
    note = ""
    capped = min(wanted, plan.max_per_search, remaining)
    if capped < wanted:
        note = (f"Searching for {capped}: " + (f"the {plan.name} plan allows up to {plan.max_per_search} per search."
                if capped == plan.max_per_search else f"you have {remaining} new leads left this month."))
    pincode = "".join(ch for ch in str(body.get("pincode") or "") if ch.isdigit())[:6]
    label = " ".join(str(body.get("place_label") or "").split())[:200]
    if center and label and not areas:
        areas = [label]
    search_id = repo.create_search(category, areas, capped, user.id, center, radius, pincode, label)
    try:
        jobs.enqueue(search_id)
    except RuntimeError as e:
        repo.update_search(search_id, status="failed", stage="Couldn't start", error=str(e))
        return fail(str(e), 503)
    return jsonify({"id": search_id, "note": note, "wanted": capped})


@bp.get("/searches")
@workspace_required
def list_searches():
    repo = ctx_repo()
    active = repo.active_searches()
    return jsonify({"searches": repo.list_searches(), "active": active[0]["id"] if active else None})


@bp.get("/searches/<int:search_id>")
@workspace_required
def get_search(search_id):
    s = ctx_repo().get_search(search_id, public=True)
    return jsonify(s) if s else fail("Search not found.", 404)


@bp.get("/history")
@workspace_required
def history():
    repo = ctx_repo()
    stats = repo.search_stats()
    out = []
    for s in repo.list_searches(500):
        st = stats.get(s["id"], {})
        s.pop("log", None)
        s.update({k: int(st.get(k) or 0) for k in ("total", "contacted", "replied", "won", "declined", "no_site")})
        out.append(s)
    return jsonify({"searches": out})


@bp.delete("/searches/<int:search_id>")
@workspace_required
def delete_search(search_id):
    repo = ctx_repo()
    s = repo.get_search(search_id)
    if not s:
        return fail("Search not found.", 404)
    if s["status"] in ("queued", "running"):
        return fail("Stop the search before deleting it.", 409)
    repo.delete_search(search_id, with_leads=request.args.get("leads") == "1")
    return jsonify({"deleted": True})


@bp.post("/searches/cancel")
@workspace_required
def cancel_search():
    body = request.get_json(silent=True) or {}
    return jsonify({"cancelled": ctx_repo().request_cancel(body.get("id")) > 0})


# ---------- leads ----------

@bp.get("/leads")
@workspace_required
def list_leads():
    ws, _ = current_workspace()
    repo = WorkspaceRepo(db, ws)
    s = wsmod.load(ws)
    a = request.args
    try:
        leads = repo.list_leads(status=a.get("status"), site_type=a.get("type"), q=a.get("q"),
                                search_id=a.get("search") or None, sort=a.get("sort", "priority"))
    except ValueError:
        return fail("Bad filter.")
    return jsonify({"leads": [decorate(l, s) for l in leads]})


@bp.get("/leads/<int:lead_id>")
@workspace_required
def get_lead(lead_id):
    ws, _ = current_workspace()
    lead = WorkspaceRepo(db, ws).get_lead(lead_id)
    return jsonify(decorate(lead, wsmod.load(ws))) if lead else fail("Lead not found.", 404)


@bp.patch("/leads/<int:lead_id>")
@workspace_required
def patch_lead(lead_id):
    ws, _ = current_workspace()
    body = request.get_json(silent=True) or {}
    fields = {k: str(body[k])[:limit] for k, limit in LEAD_EDITABLE.items() if k in body}
    if "message" in fields:
        fields["message_source"] = "edited"
    lead = WorkspaceRepo(db, ws).update_lead(lead_id, **fields)
    return jsonify(decorate(lead, wsmod.load(ws))) if lead else fail("Lead not found.", 404)


@bp.delete("/leads/<int:lead_id>")
@workspace_required
def delete_lead(lead_id):
    ctx_repo().delete_lead(lead_id)
    return jsonify({"deleted": True})


@bp.post("/leads/<int:lead_id>/redraft")
@workspace_required
def redraft(lead_id):
    ws, _ = current_workspace()
    ctx = wsmod.context(db, ws)
    lead = ctx.repo.get_lead(lead_id)
    if not lead:
        return fail("Lead not found.", 404)
    if ctx.repo.rewrites_remaining() <= 0:
        return fail(f"You've used this month's {ctx.plan.rewrites} AI rewrites. You can still edit messages by hand.",
                    402, upgrade=True)
    if limited(f"redraft:{ws.id}", 20, 60):
        return fail("Too many rewrites at once. Wait a minute.", 429)
    text, source, err = pipeline.redraft(ctx, lead)
    if source != "template":
        ctx.repo.bump("rewrites")
    out = decorate(ctx.repo.update_lead(lead_id, message=text, message_source=source), ctx.settings)
    out["warning"] = err
    return jsonify(out)


@bp.post("/leads/<int:lead_id>/reaudit")
@workspace_required
def reaudit(lead_id):
    ws, _ = current_workspace()
    ctx = wsmod.context(db, ws)
    lead = ctx.repo.get_lead(lead_id)
    if not lead:
        return fail("Lead not found.", 404)
    if limited(f"reaudit:{ws.id}", 30, 600):
        return fail("Too many website checks at once. Wait a few minutes.", 429)
    return jsonify(decorate(ctx.repo.update_lead(lead_id, **pipeline.reaudit(ctx, lead)), ctx.settings))


TRANSITIONS = {
    "sent": {"status": "sent", "stamp": "sent_at", "event": "sent"},
    "followed_up": {"status": "followed_up", "stamp": "followup_at", "event": "followed_up"},
    "replied": {"status": "replied", "stamp": "replied_at", "event": "replied"},
    "won": {"status": "won", "event": "won"},
    "no": {"status": "no", "event": "no"},
    "skipped": {"status": "skipped", "event": "skipped"},
    "new": {"status": "new"},
}


@bp.post("/leads/<int:lead_id>/mark")
@workspace_required
def mark(lead_id):
    ws, _ = current_workspace()
    repo = WorkspaceRepo(db, ws)
    action = (request.get_json(silent=True) or {}).get("action")
    t = TRANSITIONS.get(action)
    lead = repo.get_lead(lead_id)
    if not t or not lead:
        return fail("Unknown action or lead.")
    fields = {"status": t["status"]}
    if t.get("stamp"):
        fields[t["stamp"]] = datetime.now(timezone.utc)
    if action == "new":
        # Undo: put it back in the queue and forget today's send.
        fields.update(sent_at=None, followup_at=None, replied_at=None)
        repo.remove_last_event(lead_id, "sent")
        repo.remove_dnc(lead.get("phone_digits"))
    if action == "no":
        repo.add_dnc(lead.get("phone_digits"), lead.get("name"))
    if t.get("event"):
        repo.add_event(lead_id, t["event"])
    return jsonify(decorate(repo.update_lead(lead_id, **fields), wsmod.load(ws)))


# ---------- sending ----------

@bp.get("/queue")
@workspace_required
def queue():
    ws, _ = current_workspace()
    repo = WorkspaceRepo(db, ws)
    s = wsmod.load(ws)
    return jsonify({
        "queue": [decorate(l, s) for l in repo.queue()],
        "followups": [decorate(l, s) for l in repo.followups_due(int(s.get("followup_after_days", 4)))],
        "sent_today": repo.sent_today(),
        "target": s.get("daily_send_target", 15),
    })


# ---------- export ----------

@bp.get("/export")
@workspace_required
def export_xlsx():
    ws, _ = current_workspace()
    if limited(f"export:{ws.id}", 30, 3600):
        return fail("Too many downloads. Try again later.", 429)
    a = request.args
    s = wsmod.load(ws)
    repo = WorkspaceRepo(db, ws)
    leads = repo.list_leads(status=a.get("status"), site_type=a.get("type"), q=a.get("q"),
                            search_id=a.get("search") or None, sort=a.get("sort", "priority"), limit=5000)
    search = repo.get_search(int(a["search"])) if (a.get("search") or "").isdigit() else None
    title = "Leads"
    if search:  # "Interior Designer Jaipur": the sheet tab names the search it came from
        place = (search.get("areas") or [""])[0].split(",")[0]
        title = " ".join(f"{search.get('category') or ''} {place}".split()).title()
    data = export.export(leads, link_style=s.get("link_style", "web"), title=title)
    name = f"leads-{local_now():%Y%m%d-%H%M}.xlsx"
    return Response(data, mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})
