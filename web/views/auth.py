"""Sign up, sign in, email verification, password reset and invite acceptance (server-rendered forms)."""
from datetime import timedelta

from flask import Blueprint, flash, redirect, render_template, request, session, url_for
from sqlalchemy import func, select

from .. import mailer, plans
from ..config import Config
from ..database import db, utcnow
from ..models import Invite, Membership, User, Workspace
from ..security import (burn_time, check_password, client_ip, current_user, hash_invite, hash_password, limited,
                        login_required, login_user, logout_user, make_token, password_problem, use_token)

bp = Blueprint("auth", __name__)

DISPOSABLE = {"mailinator.com", "guerrillamail.com", "10minutemail.com", "tempmail.com", "temp-mail.org",
              "yopmail.com", "trashmail.com", "getnada.com", "sharklasers.com", "dispostable.com",
              "maildrop.cc", "throwawaymail.com", "fakeinbox.com", "mintemail.com", "emailondeck.com"}
LOCK_AFTER = 8
LOCK_FOR = timedelta(minutes=15)


def safe_next(target, default="/app"):
    """Only same-site paths, never //evil.com or https://evil.com."""
    if target and target.startswith("/") and not target.startswith("//") and "\\" not in target:
        return target
    return default


def _email(raw):
    return str(raw or "").strip().lower()[:254]


def _valid_email(email):
    if email.count("@") != 1:
        return False
    local, domain = email.split("@")
    return bool(local) and "." in domain and " " not in email and len(domain) > 3


def send_verification(user):
    token = make_token(user, "verify", hours=48)
    mailer.verify_email(user.email, f"{Config.APP_URL}/verify/{token}")


def _accept_invite(user, token):
    """Add the user to the inviting workspace if the invite is valid and addressed to them."""
    inv = db.scalar(select(Invite).where(Invite.token_hash == hash_invite(token)))
    if not inv or inv.accepted_at or inv.expires_at < utcnow():
        return "This invite has expired or was already used. Ask for a new one."
    if inv.email != user.email:
        return f"This invite was sent to {inv.email}. Sign in with that email to accept it."
    if not db.query(Membership).filter_by(workspace_id=inv.workspace_id, user_id=user.id).first():
        db.add(Membership(workspace_id=inv.workspace_id, user_id=user.id, role="member"))
    inv.accepted_at = utcnow()
    user.current_workspace_id = inv.workspace_id
    if not user.email_verified_at:
        user.email_verified_at = utcnow()  # they opened a link sent to this address
    db.commit()
    return None


@bp.route("/signup", methods=["GET", "POST"])
def signup():
    if current_user():
        return redirect("/app")
    plan = request.args.get("plan", "") if request.args.get("plan") in plans.PAID else ""
    interval = request.args.get("interval", "monthly") if request.args.get("interval") in plans.INTERVALS else "monthly"
    if request.method == "GET":
        return render_template("auth/signup.html", plan=plan, interval=interval, email=request.args.get("email", ""))

    name = " ".join(str(request.form.get("name") or "").split())[:120]
    email = _email(request.form.get("email"))
    password = request.form.get("password") or ""
    error = None
    if limited(f"signup:{client_ip()}", 5, 3600) or limited(f"signup-day:{client_ip()}", 20, 86400):
        error = "Too many sign-ups from your network. Try again in an hour."
    elif not name:
        error = "Tell us your name. It goes into your messages."
    elif not _valid_email(email):
        error = "Enter a valid email address."
    elif email.split("@")[1] in DISPOSABLE:
        error = "Please use your real email address. We send your login links there."
    elif not request.form.get("terms"):
        error = "Please accept the Terms and Privacy Policy to continue."
    else:
        error = password_problem(password, email)
    if not error and db.scalar(select(User.id).where(func.lower(User.email) == email)):
        error = "An account with this email already exists. Sign in instead, or reset your password."
    if error:
        return render_template("auth/signup.html", error=error, name=name, email=email, plan=plan,
                               interval=interval), 400

    user = User(email=email, name=name, password_hash=hash_password(password), signup_ip=client_ip())
    db.add(user)
    db.flush()
    first = name.split(" ")[0]
    ws = Workspace(name=f"{first}'s workspace", owner_id=user.id, plan="free",
                   settings={"my_name": name})
    db.add(ws)
    db.flush()
    db.add(Membership(workspace_id=ws.id, user_id=user.id, role="owner"))
    user.current_workspace_id = ws.id
    db.commit()
    invite_token = session.pop("invite", None)  # read before login_user() clears the session
    login_user(user)
    if invite_token:
        msg = _accept_invite(user, invite_token)
        if msg:
            flash(msg, "error")
    if not user.email_verified_at:
        send_verification(user)
    dest = "/app#billing?plan=" + plan + "&interval=" + interval if plan else "/app#welcome"
    return redirect(dest)


@bp.route("/login", methods=["GET", "POST"])
def login():
    nxt = safe_next(request.values.get("next"))
    if current_user():
        return redirect(nxt)
    if request.method == "GET":
        return render_template("auth/login.html", next=nxt)

    email = _email(request.form.get("email"))
    password = request.form.get("password") or ""
    if limited(f"login-ip:{client_ip()}", 30, 900) or limited(f"login:{email}", 10, 900):
        return render_template("auth/login.html", error="Too many attempts. Wait 15 minutes and try again.",
                               email=email, next=nxt), 429
    user = db.scalar(select(User).where(func.lower(User.email) == email))
    if user and user.locked_until and user.locked_until > utcnow():
        return render_template("auth/login.html", email=email, next=nxt,
                               error="This account is locked for a few minutes after too many wrong passwords. "
                                     "Reset your password if you've forgotten it."), 429
    if not user:
        burn_time(password)
    if not user or not check_password(user, password):
        if user:
            user.failed_logins += 1
            if user.failed_logins >= LOCK_AFTER:
                user.locked_until = utcnow() + LOCK_FOR
                user.failed_logins = 0
            db.commit()
        return render_template("auth/login.html", error="That email and password don't match.",
                               email=email, next=nxt), 401
    invite_token = session.pop("invite", None)  # read before login_user() clears the session
    login_user(user)
    if invite_token:
        msg = _accept_invite(user, invite_token)
        if msg:
            flash(msg, "error")
        return redirect("/app")
    return redirect(nxt)


@bp.post("/logout")
def logout():
    logout_user()
    return redirect("/")


@bp.get("/verify/<token>")
def verify(token):
    user = use_token(token, "verify")
    if not user:
        return render_template("auth/message.html", title="This link has expired",
                               body="Sign in and we'll send you a fresh confirmation link.",
                               action=("Sign in", url_for("auth.login"))), 400
    user.email_verified_at = user.email_verified_at or utcnow()
    db.commit()
    if not current_user():
        login_user(user)
    flash("Email confirmed. You're ready to run your first search.", "ok")
    return redirect("/app#find")


@bp.post("/verify/resend")
@login_required
def resend_verification():
    user = current_user()
    if user.email_verified_at:
        return {"ok": True, "verified": True}
    if limited(f"verify-resend:{user.id}", 3, 3600):
        return {"error": "We've sent a few already. Check your spam folder, or try again in an hour."}, 429
    send_verification(user)
    return {"ok": True}


@bp.route("/forgot", methods=["GET", "POST"])
def forgot():
    if request.method == "GET":
        return render_template("auth/forgot.html")
    email = _email(request.form.get("email"))
    if not limited(f"forgot-ip:{client_ip()}", 10, 3600) and not limited(f"forgot:{email}", 3, 3600):
        user = db.scalar(select(User).where(func.lower(User.email) == email))
        if user:
            token = make_token(user, "reset", hours=1)
            mailer.reset_password(user.email, f"{Config.APP_URL}/reset/{token}")
    # Same answer either way, so the form can't be used to find out who has an account.
    return render_template("auth/message.html", title="Check your email",
                           body=f"If an account exists for {email}, we've sent a link to reset its password. "
                                "It works for 1 hour.", action=("Back to sign in", url_for("auth.login")))


@bp.route("/reset/<token>", methods=["GET", "POST"])
def reset(token):
    from ..security import peek_token
    row = peek_token(token, "reset")
    if not row:
        return render_template("auth/message.html", title="This link has expired",
                               body="Reset links work for 1 hour. Ask for a new one.",
                               action=("Reset password", url_for("auth.forgot"))), 400
    if request.method == "GET":
        return render_template("auth/reset.html", token=token)
    user = db.get(User, row.user_id)
    password = request.form.get("password") or ""
    problem = password_problem(password, user.email)
    if problem:
        return render_template("auth/reset.html", token=token, error=problem), 400
    use_token(token, "reset")
    user.password_hash = hash_password(password)
    user.session_version += 1  # sign out everywhere else
    user.failed_logins, user.locked_until = 0, None
    if not user.email_verified_at:
        user.email_verified_at = utcnow()  # they proved they own the inbox
    db.commit()
    login_user(user)
    flash("Password changed. You're signed in.", "ok")
    return redirect("/app")


@bp.get("/invite/<token>")
def invite(token):
    inv = db.scalar(select(Invite).where(Invite.token_hash == hash_invite(token)))
    if not inv or inv.accepted_at or inv.expires_at < utcnow():
        return render_template("auth/message.html", title="This invite has expired",
                               body="Invites work for 7 days. Ask the workspace owner to send a new one.",
                               action=("Go to homepage", "/")), 400
    ws = db.get(Workspace, inv.workspace_id)
    user = current_user()
    if user:
        msg = _accept_invite(user, token)
        if msg:
            return render_template("auth/message.html", title="Can't accept this invite", body=msg,
                                   action=("Open the app", "/app")), 400
        flash(f"You've joined {ws.name}.", "ok")
        return redirect("/app")
    session["invite"] = token
    exists = db.scalar(select(User.id).where(func.lower(User.email) == inv.email))
    return render_template("auth/invite.html", workspace=ws.name, email=inv.email, exists=bool(exists))
