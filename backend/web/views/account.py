"""Account management: name, password, sessions, deletion."""
from flask import Blueprint, jsonify, request
from sqlalchemy import select

from .. import billing, mailer
from ..database import db
from ..models import Workspace
from ..security import (check_password, current_user, hash_password, limited, login_required, logout_user,
                        password_problem)

bp = Blueprint("account", __name__, url_prefix="/api")


def fail(message, code=400):
    return jsonify({"error": message}), code


# ---------- account ----------

@bp.post("/account")
@login_required
def update_account():
    user = current_user()
    name = " ".join(str((request.get_json(silent=True) or {}).get("name") or "").split())[:120]
    user.name = name
    db.commit()
    return jsonify({"ok": True, "name": name})


@bp.post("/account/password")
@login_required
def change_password():
    user = current_user()
    body = request.get_json(silent=True) or {}
    if limited(f"pwchange:{user.id}", 10, 3600):
        return fail("Too many attempts. Try again later.", 429)
    if not check_password(user, body.get("current")):
        return fail("Your current password is wrong.", 403)
    problem = password_problem(body.get("new") or "", user.email)
    if problem:
        return fail(problem)
    user.password_hash = hash_password(body["new"])
    user.session_version += 1  # signs out every other device
    db.commit()
    mailer.password_changed(user)
    from ..security import login_user
    login_user(user)
    return jsonify({"ok": True})


@bp.post("/account/logout-all")
@login_required
def logout_all():
    user = current_user()
    user.session_version += 1
    db.commit()
    logout_user()
    return jsonify({"ok": True})


@bp.post("/account/delete")
@login_required
def delete_account():
    """Delete the user, and every workspace they own (with its leads, searches and subscription)."""
    user = current_user()
    body = request.get_json(silent=True) or {}
    if user.has_password:
        if not check_password(user, body.get("password")):
            return fail("Your password is wrong.", 403)
    elif str(body.get("password") or "").strip().lower() != user.email.lower():
        return fail("Type your email address to confirm.", 403)
    owned = db.scalars(select(Workspace).where(Workspace.owner_id == user.id)).all()
    for ws in owned:
        sub = billing.live_subscription(ws.id)
        if sub:
            try:
                billing._rzp("POST", f"/subscriptions/{sub.provider_id}/cancel", {"cancel_at_cycle_end": 0})
            except billing.BillingError:
                return fail("We couldn't cancel your subscription automatically. Cancel it under Billing first, "
                            "or contact support.", 502)
        db.delete(ws)
    db.flush()
    db.delete(user)
    db.commit()
    logout_user()
    return jsonify({"ok": True})
