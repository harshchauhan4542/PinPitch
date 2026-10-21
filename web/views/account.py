"""Team members, invites, workspace switching and account management."""
import secrets
from datetime import timedelta

from flask import Blueprint, jsonify, request
from sqlalchemy import delete, func, select

from .. import billing, mailer, plans
from ..config import Config
from ..database import db, utcnow
from ..models import Invite, Membership, User, Workspace
from ..security import (check_password, current_user, current_workspace, hash_invite, hash_password, limited,
                        login_required, logout_user, owner_required, password_problem, workspace_required)

bp = Blueprint("account", __name__, url_prefix="/api")


def fail(message, code=400):
    return jsonify({"error": message}), code


def _seats_used(ws_id):
    members = db.scalar(select(func.count()).select_from(Membership).where(Membership.workspace_id == ws_id))
    invites = db.scalar(select(func.count()).select_from(Invite).where(
        Invite.workspace_id == ws_id, Invite.accepted_at.is_(None), Invite.expires_at > utcnow()))
    return members + invites


# ---------- team ----------

@bp.get("/team")
@workspace_required
def team():
    ws, role = current_workspace()
    rows = db.execute(select(User.id, User.name, User.email, Membership.role, Membership.created_at)
                      .join(Membership, Membership.user_id == User.id)
                      .where(Membership.workspace_id == ws.id).order_by(Membership.id)).all()
    invites = db.scalars(select(Invite).where(Invite.workspace_id == ws.id, Invite.accepted_at.is_(None),
                                              Invite.expires_at > utcnow()).order_by(Invite.id)).all()
    plan = plans.get(ws.plan)
    return jsonify({
        "workspace": {"id": ws.id, "name": ws.name},
        "members": [{"id": i, "name": n, "email": e, "role": r} for i, n, e, r, _ in rows],
        "invites": [{"id": i.id, "email": i.email} for i in invites] if role == "owner" else [],
        "seats": plan.seats, "seats_used": _seats_used(ws.id), "can_manage": role == "owner",
    })


@bp.post("/team/rename")
@owner_required
def rename_workspace():
    ws, _ = current_workspace()
    name = " ".join(str((request.get_json(silent=True) or {}).get("name") or "").split())[:80]
    if not name:
        return fail("Give the workspace a name.")
    ws.name = name
    db.commit()
    return jsonify({"ok": True, "name": name})


@bp.post("/team/invite")
@owner_required
def invite():
    ws, _ = current_workspace()
    user = current_user()
    email = str((request.get_json(silent=True) or {}).get("email") or "").strip().lower()[:254]
    if "@" not in email or "." not in email.split("@")[-1]:
        return fail("Enter a valid email address.")
    plan = plans.get(ws.plan)
    if _seats_used(ws.id) >= plan.seats:
        return fail(f"The {plan.name} plan has {plan.seats} seat{'s' if plan.seats > 1 else ''}. "
                    "Upgrade to Pro or Agency to add teammates.", 402)
    if limited(f"invite:{ws.id}", 20, 86400):
        return fail("Too many invites today.", 429)
    existing = db.scalar(select(User).where(func.lower(User.email) == email))
    if existing and db.query(Membership).filter_by(workspace_id=ws.id, user_id=existing.id).first():
        return fail("They're already in this workspace.")
    db.execute(delete(Invite).where(Invite.workspace_id == ws.id, Invite.email == email, Invite.accepted_at.is_(None)))
    token = secrets.token_urlsafe(32)
    db.add(Invite(workspace_id=ws.id, email=email, token_hash=hash_invite(token), invited_by=user.id,
                  expires_at=utcnow() + timedelta(days=7)))
    db.commit()
    mailer.invite(email, user.name or user.email, ws.name, f"{Config.APP_URL}/invite/{token}")
    return jsonify({"ok": True})


@bp.delete("/team/invites/<int:invite_id>")
@owner_required
def revoke_invite(invite_id):
    ws, _ = current_workspace()
    db.execute(delete(Invite).where(Invite.workspace_id == ws.id, Invite.id == invite_id))
    db.commit()
    return jsonify({"ok": True})


@bp.delete("/team/members/<int:user_id>")
@workspace_required
def remove_member(user_id):
    """Owners remove teammates; any member can remove themselves (leave)."""
    ws, role = current_workspace()
    me = current_user()
    if user_id != me.id and role != "owner":
        return fail("Only the workspace owner can remove teammates.", 403)
    m = db.query(Membership).filter_by(workspace_id=ws.id, user_id=user_id).one_or_none()
    if not m:
        return fail("Not a member of this workspace.", 404)
    if m.role == "owner":
        return fail("The owner can't leave their own workspace. Delete the account instead.")
    db.delete(m)
    target = db.get(User, user_id)
    if target and target.current_workspace_id == ws.id:
        target.current_workspace_id = None
    db.commit()
    return jsonify({"ok": True})


@bp.post("/workspaces/switch")
@login_required
def switch_workspace():
    user = current_user()
    ws_id = (request.get_json(silent=True) or {}).get("id")
    m = db.query(Membership).filter_by(user_id=user.id, workspace_id=int(ws_id or 0)).one_or_none()
    if not m:
        return fail("You're not a member of that workspace.", 403)
    user.current_workspace_id = m.workspace_id
    db.commit()
    return jsonify({"ok": True})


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
    if not check_password(user, body.get("password")):
        return fail("Your password is wrong.", 403)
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
