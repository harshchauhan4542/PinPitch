"""Sign up, sign in, email verification and password reset (server-rendered forms)."""
from datetime import timedelta

from flask import Blueprint, flash, redirect, render_template, request, url_for
from sqlalchemy import func, select

from .. import mailer, plans
from ..config import Config
from ..database import db, utcnow
from ..models import Membership, User, Workspace
from ..security import (burn_time, check_password, client_ip, current_user, hash_password, limited,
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


def create_account(name, email, password):
    """New user with their own private workspace. password=None for Google-only accounts."""
    import secrets as _secrets
    user = User(email=email, name=name[:120], signup_ip=client_ip(), has_password=password is not None,
                password_hash=hash_password(password if password is not None else _secrets.token_urlsafe(32)))
    db.add(user)
    db.flush()
    first = name.split(" ")[0]
    ws = Workspace(name=f"{first}'s workspace", owner_id=user.id, plan="free", settings={"my_name": name[:80]})
    db.add(ws)
    db.flush()
    db.add(Membership(workspace_id=ws.id, user_id=user.id, role="owner"))
    user.current_workspace_id = ws.id
    db.commit()
    return user


def send_verification(user):
    token = make_token(user, "verify", hours=48)
    return mailer.verify_email(user, f"{Config.APP_URL}/verify/{token}")


@bp.route("/signup", methods=["GET", "POST"])
def signup():
    if current_user():
        return redirect("/app")
    plan = request.args.get("plan", "") if request.args.get("plan") in plans.PAID and Config.billing_enabled() else ""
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

    user = create_account(name, email, password)
    login_user(user)
    if not user.email_verified_at and not send_verification(user):
        flash("Your account is ready, but we couldn't send the confirmation email just now. "
              "Use \"Resend link\" at the top of the page in a minute.", "error")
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
    if user and not user.has_password:
        return render_template("auth/login.html", email=email, next=nxt,
                               error="This account signs in with Google. Use \"Continue with Google\", or set a "
                                     "password with \"Forgot it?\"."), 401
    if not user or not check_password(user, password):
        if user:
            user.failed_logins += 1
            if user.failed_logins >= LOCK_AFTER:
                user.locked_until = utcnow() + LOCK_FOR
                user.failed_logins = 0
            db.commit()
        return render_template("auth/login.html", error="That email and password don't match.",
                               email=email, next=nxt), 401
    login_user(user)
    return redirect(nxt)


@bp.get("/signin")
def signin_alias():
    return redirect(url_for("auth.login", **request.args))


@bp.route("/logout", methods=["GET", "POST"])
@bp.route("/signout", methods=["GET", "POST"])
def logout():
    """GET shows a "Sign out?" page; POST (with the CSRF token) signs out."""
    user = current_user()
    if request.method == "GET":
        if not user:
            return redirect(url_for("auth.login"))
        return render_template("auth/signout.html", email=user.email)
    logout_user()
    flash("You've been signed out.", "ok")
    return redirect(url_for("auth.login"))


@bp.get("/verify/<token>")
def verify(token):
    user = use_token(token, "verify")
    if not user:
        return render_template("auth/message.html", title="This link has expired",
                               body="Sign in and we'll send you a fresh confirmation link.",
                               action=("Sign in", url_for("auth.login"))), 400
    first_time = user.email_verified_at is None
    user.email_verified_at = user.email_verified_at or utcnow()
    db.commit()
    if first_time:
        mailer.welcome(user)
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
    if not send_verification(user):
        return {"error": "We couldn't send the email just now. Please try again in a minute."}, 502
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
            mailer.reset_password(user, f"{Config.APP_URL}/reset/{token}")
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
    user.has_password = True
    user.session_version += 1  # sign out everywhere else
    user.failed_logins, user.locked_until = 0, None
    if not user.email_verified_at:
        user.email_verified_at = utcnow()  # they proved they own the inbox
    db.commit()
    mailer.password_changed(user)
    login_user(user)
    flash("Password changed. You're signed in.", "ok")
    return redirect("/app")
