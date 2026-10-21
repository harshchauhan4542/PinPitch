"""Sessions, CSRF, rate limits, tokens and security headers."""
import hashlib
import hmac
import secrets
import time
from datetime import timedelta
from functools import wraps

from flask import abort, g, jsonify, redirect, request, session, url_for
from sqlalchemy import delete, select
from werkzeug.security import check_password_hash, generate_password_hash

from .config import Config
from .database import db, utcnow
from .models import Membership, RateLimit, Token, User, Workspace
from .repo import increment

# ---------- passwords ----------

COMMON_PASSWORDS = {"password", "12345678", "123456789", "1234567890", "qwerty123", "password1", "iloveyou",
                    "11111111", "00000000", "abcd1234", "admin123", "welcome1", "india123", "qwertyuiop"}


def password_problem(pw, email=""):
    if len(pw or "") < 8:
        return "Use at least 8 characters."
    if len(pw) > 128:
        return "Use at most 128 characters."
    if pw.lower() in COMMON_PASSWORDS or (email and pw.lower() == email.split("@")[0].lower()):
        return "That password is too easy to guess. Pick another."
    return None


def hash_password(pw):
    return generate_password_hash(pw, method="scrypt")


def check_password(user, pw):
    return bool(user and pw) and check_password_hash(user.password_hash, pw)


DUMMY_HASH = generate_password_hash("not-a-real-password", method="scrypt")


def burn_time(pw):
    """Same work as a real check, so response time doesn't reveal whether an email exists."""
    check_password_hash(DUMMY_HASH, pw or "")


# ---------- one-time tokens ----------

def _digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def make_token(user, purpose, hours):
    token = secrets.token_urlsafe(32)
    db.execute(delete(Token).where(Token.user_id == user.id, Token.purpose == purpose, Token.used_at.is_(None)))
    db.add(Token(user_id=user.id, purpose=purpose, token_hash=_digest(token),
                 expires_at=utcnow() + timedelta(hours=hours)))
    db.commit()
    return token


def use_token(token, purpose):
    """Return the user for a valid, unused, unexpired token and mark it used."""
    if not token or len(token) > 100:
        return None
    row = db.query(Token).filter_by(token_hash=_digest(token), purpose=purpose).one_or_none()
    if not row or row.used_at or row.expires_at < utcnow():
        return None
    row.used_at = utcnow()
    db.commit()
    return db.get(User, row.user_id)


def peek_token(token, purpose):
    if not token or len(token) > 100:
        return None
    row = db.query(Token).filter_by(token_hash=_digest(token), purpose=purpose).one_or_none()
    if not row or row.used_at or row.expires_at < utcnow():
        return None
    return row


# ---------- login session ----------

def login_user(user):
    session.clear()
    session.permanent = True
    session["uid"] = user.id
    session["ver"] = user.session_version
    session["csrf"] = secrets.token_urlsafe(24)
    user.last_login_at = utcnow()
    user.failed_logins = 0
    user.locked_until = None
    db.commit()


def logout_user():
    session.clear()


def current_user():
    if "user" in g:
        return g.user
    g.user = None
    uid = session.get("uid")
    if uid:
        user = db.get(User, uid)
        if user and user.session_version == session.get("ver"):
            g.user = user
        else:
            session.clear()
    return g.user


def current_workspace():
    """The workspace the signed-in user is working in (checked against memberships every request)."""
    if "workspace" in g:
        return g.workspace, g.role
    g.workspace, g.role = None, None
    user = current_user()
    if not user:
        return None, None
    m = None
    if user.current_workspace_id:
        m = db.query(Membership).filter_by(user_id=user.id, workspace_id=user.current_workspace_id).one_or_none()
    if m is None:
        m = db.query(Membership).filter_by(user_id=user.id).order_by(Membership.id).first()
        if m is None:
            m = _restore_workspace(user)
        user.current_workspace_id = m.workspace_id
        db.commit()
    if m:
        g.workspace, g.role = db.get(Workspace, m.workspace_id), m.role
    return g.workspace, g.role


def _restore_workspace(user):
    """A signed-in user must always have a workspace. Re-link the one they own, or create a fresh one.
    Only workspaces whose owner_id is this user are ever re-linked, never anyone else's."""
    import logging
    ws = db.query(Workspace).filter_by(owner_id=user.id).order_by(Workspace.id).first()
    if ws is None:
        first = (user.name or user.email).split(" ")[0]
        ws = Workspace(name=f"{first}'s workspace", owner_id=user.id, plan="free", settings={"my_name": user.name or ""})
        db.add(ws)
        db.flush()
    m = Membership(workspace_id=ws.id, user_id=user.id, role="owner")
    db.add(m)
    db.flush()
    logging.getLogger("app").warning("user %s had no workspace; linked workspace %s", user.id, ws.id)
    return m


def is_admin(user):
    return bool(user) and user.email.lower() in Config.ADMIN_EMAILS and user.email_verified_at is not None


def login_required(view):
    @wraps(view)
    def wrapper(*a, **kw):
        if not current_user():
            if request.path.startswith("/api/"):
                return jsonify({"error": "Please sign in again.", "auth": True}), 401
            return redirect(url_for("auth.login", next=request.full_path.rstrip("?")))
        return view(*a, **kw)
    return wrapper


def workspace_required(view):
    @wraps(view)
    @login_required
    def wrapper(*a, **kw):
        ws, _ = current_workspace()
        if not ws:
            return jsonify({"error": "No workspace found for your account."}), 403
        return view(*a, **kw)
    return wrapper


def owner_required(view):
    @wraps(view)
    @workspace_required
    def wrapper(*a, **kw):
        _, role = current_workspace()
        if role != "owner":
            return jsonify({"error": "Only the workspace owner can do this."}), 403
        return view(*a, **kw)
    return wrapper


def admin_required(view):
    @wraps(view)
    @login_required
    def wrapper(*a, **kw):
        user = current_user()
        if not is_admin(user):
            from flask import render_template
            if user.email.lower() in Config.ADMIN_EMAILS:
                body = (f"You're signed in as the admin email {user.email}, but it isn't confirmed yet. "
                        "Open the confirmation email we sent you (check Spam too), or resend it from the app.")
                return render_template("auth/message.html", title="Confirm your email first", body=body,
                                       action=("Go to the app", "/app")), 403
            body = (f"You're signed in as {user.email}, which isn't an admin account. "
                    "Sign out and sign in with the admin email to open this page.")
            return render_template("auth/message.html", title="Admins only", body=body,
                                   action=("Go to the app", "/app")), 403
        return view(*a, **kw)
    return wrapper


# ---------- CSRF ----------

CSRF_EXEMPT_PREFIXES = ("/billing/webhook", "/internal/")


def csrf_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(24)
    return session["csrf"]


def check_csrf():
    if request.method in ("GET", "HEAD", "OPTIONS") or request.path.startswith(CSRF_EXEMPT_PREFIXES):
        return None
    sent = request.headers.get("X-CSRF-Token") or request.form.get("csrf_token") or ""
    expected = session.get("csrf") or ""
    if not expected or not hmac.compare_digest(sent, expected):
        if request.path.startswith("/api/"):
            return jsonify({"error": "Your session expired. Reload the page and try again.", "auth": True}), 403
        abort(400, "Your form expired. Go back, reload the page and try again.")
    return None


# ---------- rate limits (database-backed, so they hold across several servers) ----------

def client_ip():
    if Config.TRUST_PROXY:
        cf = request.headers.get("CF-Connecting-IP")
        if cf:
            return cf.strip()
        fwd = request.headers.get("X-Forwarded-For", "")
        if fwd:
            return fwd.split(",")[0].strip()
    return request.remote_addr or "unknown"


def hit(key, limit, window_seconds):
    """Count one hit; return True while still within the limit."""
    s = db()
    key = f"{key}:{window_seconds}"[:200]
    window = int(time.time() // window_seconds) * window_seconds  # window start, in epoch seconds
    increment(s, RateLimit, {"key": key, "window": window}, 1)
    s.commit()
    count = s.scalar(select(RateLimit.count).where(RateLimit.key == key, RateLimit.window == window))
    return (count or 0) <= limit


def limited(key, limit, window_seconds):
    return not hit(key, limit, window_seconds)


def cleanup_rate_limits():
    db.execute(delete(RateLimit).where(RateLimit.window < int(time.time()) - 2 * 86400))
    db.commit()


# ---------- headers ----------

def security_headers(resp):
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    resp.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=(self), payment=(self)")
    tiles = Config.MAP_TILE_URL.split("/{")[0].replace("{s}.", "")
    resp.headers.setdefault("Content-Security-Policy", "; ".join([
        "default-src 'self'",
        "script-src 'self' https://checkout.razorpay.com",
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com",
        "font-src 'self' https://fonts.gstatic.com",
        f"img-src 'self' data: https://*.tile.openstreetmap.org {tiles} https://*.razorpay.com",
        "connect-src 'self' https://*.razorpay.com",
        "frame-src https://api.razorpay.com https://checkout.razorpay.com",
        "form-action 'self'",
        "base-uri 'self'",
        "frame-ancestors 'none'",
    ]))
    if Config.IS_PROD:
        resp.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    return resp
