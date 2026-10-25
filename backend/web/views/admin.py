"""Operator console for ADMIN_EMAILS: signups, plans, usage and platform Google spend."""
from flask import Blueprint, abort, flash, redirect, render_template, request
from sqlalchemy import func, select

from .. import plans
from ..config import Config
from ..database import db
from ..models import Lead, Search, Subscription, User, Usage, Workspace
from ..repo import month_key, platform_usage
from ..security import admin_required

bp = Blueprint("admin", __name__, url_prefix="/admin")


@bp.get("/")
@admin_required
def index():
    month = month_key()
    q = (request.args.get("q") or "").strip().lower()
    stmt = (select(Workspace, User.email).join(User, User.id == Workspace.owner_id, isouter=True)
            .order_by(Workspace.id.desc()).limit(200))
    if q:
        stmt = stmt.where(func.lower(User.email).contains(q) | func.lower(Workspace.name).contains(q))
    rows = db.execute(stmt).all()
    used = dict(db.execute(select(Usage.workspace_id, Usage.count).where(
        Usage.period == month, Usage.metric == "leads")).all())
    lookups = dict(db.execute(select(Usage.workspace_id, Usage.count).where(
        Usage.period == month, Usage.metric == "places")).all())
    by_plan = dict(db.execute(select(Workspace.plan, func.count()).group_by(Workspace.plan)).all())
    mrr = sum(plans.get(p).price_monthly * n for p, n in db.execute(
        select(Subscription.plan, func.count()).where(Subscription.status == "active", Subscription.interval == "monthly")
        .group_by(Subscription.plan)).all())
    mrr += sum(round(plans.get(p).price_yearly / 12) * n for p, n in db.execute(
        select(Subscription.plan, func.count()).where(Subscription.status == "active", Subscription.interval == "yearly")
        .group_by(Subscription.plan)).all())
    stats = {
        "users": db.scalar(select(func.count()).select_from(User)),
        "verified": db.scalar(select(func.count()).select_from(User).where(User.email_verified_at.is_not(None))),
        "leads_total": db.scalar(select(func.count()).select_from(Lead)),
        "searches_failed": db.scalar(select(func.count()).select_from(Search).where(Search.status == "failed")),
        "places_month": platform_usage(db, "places"),
        "places_cap": Config.PLATFORM_MONTHLY_PLACES_CAP,
        "gemini_month": platform_usage(db, "gemini"),
        "by_plan": by_plan, "mrr": mrr,
    }
    effective = {ws.id: plans.for_workspace(ws) for ws, _ in rows}
    return render_template("admin/index.html", rows=rows, used=used, lookups=lookups, effective=effective,
                           stats=stats, plans=plans.PLANS, q=q, month=month)


@bp.post("/workspaces/<int:ws_id>/plan")
@admin_required
def set_plan(ws_id):
    """Give a workspace a plan without billing (friends, pilots, refunds handled by hand)."""
    ws = db.get(Workspace, ws_id)
    plan = request.form.get("plan")
    if ws and plan in plans.PLANS:
        ws.plan, ws.comped = plan, plan != "free"
        db.commit()
        flash(f"{ws.name} is now on {plans.get(plan).name}.", "ok")
    return redirect("/admin/")


@bp.route("/workspaces/<int:ws_id>/limits", methods=["GET", "POST"])
@admin_required
def limits(ws_id):
    """Set this workspace's own limits; anything left blank uses its plan's value."""
    ws = db.get(Workspace, ws_id)
    if not ws:
        abort(404)
    owner = db.get(User, ws.owner_id) if ws.owner_id else None
    if request.method == "POST":
        if request.form.get("action") == "reset":
            ws.limits = {}
            db.commit()
            flash(f"{ws.name} is back on the {plans.get(ws.plan).name} plan's limits.", "ok")
            return redirect("/admin/")
        try:
            ws.limits = plans.clean_limits({**request.form.to_dict(), "languages": request.form.getlist("languages")})
        except ValueError:
            flash("Limits must be whole numbers.", "error")
            return redirect(f"/admin/workspaces/{ws_id}/limits")
        db.commit()
        flash(f"Saved custom limits for {ws.name}." if ws.limits else
              f"No custom limits: {ws.name} uses the {plans.get(ws.plan).name} plan's limits.", "ok")
        return redirect("/admin/")
    return render_template("admin/limits.html", ws=ws, owner=owner, base=plans.get(ws.plan),
                           custom=ws.limits or {}, fields=plans.LIMITS, languages=plans.ALL_LANGUAGES)


EMAILS = {  # name: (heading, button text, button path); code emails have no button
    "verify": ("Confirm your email", "", ""),
    "welcome": ("You're all set", "Open the app", "/app#welcome"),
    "reset": ("Reset your password", "", ""),
    "password_changed": ("Your password was changed", "Reset my password", "/forgot"),
}


@bp.get("/emails/<name>")
@admin_required
def preview_email(name):
    """See exactly what an account email looks like."""
    from ..mailer import _context
    from ..security import current_user
    if name not in EMAILS:
        abort(404)
    heading, button, path = EMAILS[name]
    return render_template(f"email/{name}.html", **_context(
        current_user(), subject=heading, heading=heading, preheader="", button_text=button,
        button_url=(Config.APP_URL + path) if path else "", code="482913"))


@bp.post("/emails/test")
@admin_required
def send_test_email():
    """Send the welcome email to yourself, to check that email delivery works."""
    from .. import mailer
    from ..security import current_user
    user = current_user()
    if mailer.welcome(user):
        flash(f"Test email sent to {user.email}. Check your inbox (and spam).", "ok")
    else:
        flash("Sending failed. Check the MAIL_* and SMTP_* settings and the server logs.", "error")
    return redirect("/admin/")
