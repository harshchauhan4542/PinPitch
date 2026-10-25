"""Sign up, email code (OTP) confirmation, sign in, sign out and password reset (server-rendered pages).

The flow:
    /signup  -> account created -> 6-digit code emailed -> /verify-email -> /app (onboarding)
    /login   -> /verify-email if the email isn't confirmed yet -> /app   (admin account -> /admin/)
    /forgot  -> 6-digit code emailed -> /reset (code + new password) -> signed in
    /signout -> "Sign out?" -> /login
"""
from datetime import timedelta

from flask import Blueprint, flash, redirect, render_template, request, session, url_for
from sqlalchemy import func, select

from .. import mailer, plans
from ..config import Config
from ..database import db, utcnow
from ..models import Membership, User, Workspace
from ..security import (CODE_MINUTES, apply_plan_grant, burn_time, check_code, check_password, client_ip,
                        current_user, hash_password, home_for, issue_code, limited, login_required, login_user,
                        logout_user, needs_verification, password_problem, seconds_until_resend)

bp = Blueprint("auth", __name__)

DISPOSABLE = {"mailinator.com", "guerrillamail.com", "10minutemail.com", "tempmail.com", "temp-mail.org",
              "yopmail.com", "trashmail.com", "getnada.com", "sharklasers.com", "dispostable.com",
              "maildrop.cc", "throwawaymail.com", "fakeinbox.com", "mintemail.com", "emailondeck.com"}
LOCK_AFTER = 8
LOCK_FOR = timedelta(minutes=15)
CODE_ERRORS = {
    "wrong": "That code isn't right. Check the latest email and try again.",
    "expired": "That code has expired. We've sent you a new one.",
    "locked": "Too many wrong tries for that code. We've sent you a new one.",
}
CODE_ERRORS_UNSENT = {
    "expired": "That code has expired, and we couldn't email a new one just now. Press \"send a new code\" "
               "in a minute.",
    "locked": "Too many wrong tries for that code, and we couldn't email a new one just now. Press \"send a new "
              "code\" in a minute.",
}
SEND_FAILED = "We couldn't send the email just now. Please try again in a minute."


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
    apply_plan_grant(user)
    db.commit()
    return user


def send_verify_code(user):
    return mailer.verify_code(user, issue_code(user, "verify"))


def send_reset_code(user):
    return mailer.reset_code(user, issue_code(user, "reset"))


# ---------- sign up ----------

@bp.route("/signup", methods=["GET", "POST"])
def signup():
    user = current_user()
    if user:
        return redirect(home_for(user))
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
        error = "Please use your real email address. We send your sign-in codes there."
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
    if plan:
        session["after_verify"] = f"/app#billing?plan={plan}&interval={interval}"
    if needs_verification(user):
        if not send_verify_code(user):
            flash("We couldn't send the code just now. Press \"Send a new code\" in a minute.", "error")
        return redirect("/verify-email")
    return redirect(home_for(user))


# ---------- confirm email with a code ----------

@bp.route("/verify-email", methods=["GET", "POST"])
@login_required
def verify_email():
    user = current_user()
    if not needs_verification(user):
        return redirect(home_for(user))
    if request.method == "GET":
        return render_template("auth/verify.html", email=user.email, minutes=CODE_MINUTES)
    if limited(f"verify-try:{user.id}", 20, 3600):
        return render_template("auth/verify.html", email=user.email, minutes=CODE_MINUTES,
                               error="Too many tries. Wait a while, then ask for a new code."), 429
    result = check_code(user, "verify", request.form.get("code"))
    if result != "ok":
        msg = CODE_ERRORS[result]
        if result in ("expired", "locked") and not send_verify_code(user):
            msg = CODE_ERRORS_UNSENT[result]
        return render_template("auth/verify.html", email=user.email, minutes=CODE_MINUTES, error=msg), 400
    user.email_verified_at = utcnow()
    db.commit()
    mailer.welcome(user)
    flash("Email confirmed. Welcome to " + Config.BRAND + "!", "ok")
    dest = session.pop("after_verify", None)
    home = home_for(user)
    return redirect(dest if dest and home == "/app" else (home + "#welcome" if home == "/app" else home))


@bp.post("/verify-email/resend")
@login_required
def resend_code():
    user = current_user()
    api = request.headers.get("X-CSRF-Token") is not None
    if not needs_verification(user):
        return ({"ok": True, "verified": True} if api else redirect(home_for(user)))
    wait = seconds_until_resend(user, "verify")
    if wait or limited(f"verify-resend:{user.id}", 5, 3600):
        msg = f"Please wait {wait} seconds before asking for another code." if wait else \
            "We've sent several codes already. Check your Spam folder, or try again in an hour."
        if api:
            return {"error": msg}, 429
        return render_template("auth/verify.html", email=user.email, minutes=CODE_MINUTES, error=msg), 429
    if not send_verify_code(user):
        msg = SEND_FAILED
        if api:
            return {"error": msg}, 502
        return render_template("auth/verify.html", email=user.email, minutes=CODE_MINUTES, error=msg), 502
    if api:
        return {"ok": True}
    flash(f"New code sent to {user.email}.", "ok")
    return redirect("/verify-email")


# ---------- sign in / sign out ----------

@bp.route("/login", methods=["GET", "POST"])
def login():
    nxt = safe_next(request.values.get("next"))
    user = current_user()
    if user:
        return redirect(home_for(user, nxt))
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
    if needs_verification(user) and seconds_until_resend(user, "verify") == 0:
        if not send_verify_code(user):  # they come back unconfirmed: send a fresh code
            flash("We couldn't send your code just now. Press \"send a new code\" in a minute.", "error")
    return redirect(home_for(user, nxt))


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
        return render_template("auth/signout.html", email=user.email, back=home_for(user))
    logout_user()
    flash("You've been signed out.", "ok")
    return redirect(url_for("auth.login"))


# ---------- forgot password: code + new password ----------

@bp.route("/forgot", methods=["GET", "POST"])
def forgot():
    if request.method == "GET":
        user = current_user()
        return render_template("auth/forgot.html", email=user.email if user else "")
    email = _email(request.form.get("email"))
    if not _valid_email(email):
        return render_template("auth/forgot.html", email=email, error="Enter the email you signed up with."), 400
    if limited(f"forgot-ip:{client_ip()}", 10, 3600) or limited(f"forgot:{email}", 5, 3600):
        return render_template("auth/forgot.html", email=email,
                               error="We've sent several codes already. Check your Spam folder, or try again "
                                     "in an hour."), 429
    user = db.scalar(select(User).where(func.lower(User.email) == email))
    # A code sent in the last minute still works, so a second press doesn't send another.
    if user and seconds_until_resend(user, "reset") == 0 and not send_reset_code(user):
        return render_template("auth/forgot.html", email=email, error=SEND_FAILED), 502
    # Same next step whether or not the account exists, so this can't be used to find out who has one.
    session["reset_email"] = email
    return redirect(url_for("auth.reset"))


@bp.route("/reset", methods=["GET", "POST"])
def reset():
    email = session.get("reset_email")
    if not email:
        return redirect(url_for("auth.forgot"))
    if request.method == "GET":
        return render_template("auth/reset.html", email=email, minutes=CODE_MINUTES)
    if limited(f"reset-try:{email}", 20, 3600) or limited(f"reset-try-ip:{client_ip()}", 40, 3600):
        return render_template("auth/reset.html", email=email, minutes=CODE_MINUTES,
                               error="Too many tries. Wait a while, then ask for a new code."), 429
    user = db.scalar(select(User).where(func.lower(User.email) == email))
    password = request.form.get("password") or ""
    problem = password_problem(password, email)
    if problem:
        return render_template("auth/reset.html", email=email, minutes=CODE_MINUTES, error=problem), 400
    result = check_code(user, "reset", request.form.get("code")) if user else "wrong"
    if result != "ok":
        msg = CODE_ERRORS[result]
        if result in ("expired", "locked") and user and not send_reset_code(user):
            msg = CODE_ERRORS_UNSENT[result]
        return render_template("auth/reset.html", email=email, minutes=CODE_MINUTES, error=msg), 400
    user.password_hash = hash_password(password)
    user.has_password = True
    user.session_version += 1  # sign out everywhere else
    user.failed_logins, user.locked_until = 0, None
    if not user.email_verified_at:
        user.email_verified_at = utcnow()  # they proved they own the inbox
    db.commit()
    session.pop("reset_email", None)
    mailer.password_changed(user)
    login_user(user)
    flash("Password changed. You're signed in.", "ok")
    return redirect(home_for(user))


@bp.post("/reset/resend")
def reset_resend():
    email = session.get("reset_email")
    if not email:
        return redirect(url_for("auth.forgot"))
    user = db.scalar(select(User).where(func.lower(User.email) == email))
    wait = seconds_until_resend(user, "reset") if user else 0
    if wait:
        return render_template("auth/reset.html", email=email, minutes=CODE_MINUTES,
                               error=f"Please wait {wait} seconds before asking for another code."), 429
    if limited(f"forgot:{email}", 5, 3600):
        return render_template("auth/reset.html", email=email, minutes=CODE_MINUTES,
                               error="We've sent several codes already. Check your Spam folder, or try again "
                                     "in an hour."), 429
    if user and not send_reset_code(user):
        return render_template("auth/reset.html", email=email, minutes=CODE_MINUTES, error=SEND_FAILED), 502
    flash(f"If an account exists for {email}, a new code is on its way.", "ok")
    return redirect(url_for("auth.reset"))
