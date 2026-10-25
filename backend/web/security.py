"""Sessions, who-goes-where, email codes (OTP), CSRF, rate limits and security headers."""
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


# ---------- one-time email codes (OTP) ----------

CODE_MINUTES = 10
CODE_MAX_ATTEMPTS = 5
CODE_RESEND_SECONDS = 60
CODE_LIVE_MAX = 3  # codes that work at once for one purpose


def _code_digest(user_id, purpose, code):
    from flask import current_app
    key = (current_app.secret_key or "").encode()
    return hmac.new(key, f"{user_id}:{purpose}:{code}".encode(), hashlib.sha256).hexdigest()


def _live_codes(user, purpose):
    """Unused, unexpired codes, newest first."""
    rows = (db.query(Token).filter(Token.user_id == user.id, Token.purpose == purpose, Token.used_at.is_(None))
            .order_by(Token.id.desc()).limit(CODE_LIVE_MAX).all())
    now = utcnow()
    return [r for r in rows if r.expires_at >= now]


def issue_code(user, purpose):
    """Create a fresh 6-digit code and return it. Earlier unexpired codes keep working (emails can arrive
    late or out of order, and people type the code from whichever email they open), up to CODE_LIVE_MAX."""
    code = f"{secrets.randbelow(1_000_000):06d}"
    keep = [t.id for t in _live_codes(user, purpose)[:CODE_LIVE_MAX - 1]]
    stale = delete(Token).where(Token.user_id == user.id, Token.purpose == purpose, Token.used_at.is_(None))
    if keep:
        stale = stale.where(Token.id.notin_(keep))
    db.execute(stale)
    db.add(Token(user_id=user.id, purpose=purpose, token_hash=_code_digest(user.id, purpose, code), attempts=0,
                 expires_at=utcnow() + timedelta(minutes=CODE_MINUTES)))
    db.commit()
    return code


def seconds_until_resend(user, purpose):
    row = db.query(Token).filter_by(user_id=user.id, purpose=purpose, used_at=None).order_by(Token.id.desc()).first()
    if not row:
        return 0
    waited = (utcnow() - row.created_at).total_seconds()
    return max(0, int(CODE_RESEND_SECONDS - waited))


def check_code(user, purpose, code):
    """Returns "ok", "wrong", "expired" or "locked". Any live code is accepted (see issue_code); a correct
    code works once and uses up the others. Wrong tries are counted on the newest code."""
    rows = _live_codes(user, purpose)
    if not rows:
        return "expired"
    newest = rows[0]
    code = "".join(ch for ch in str(code or "") if ch.isdigit())
    digest = _code_digest(user.id, purpose, code)
    match = len(code) == 6 and next((r for r in rows if hmac.compare_digest(r.token_hash, digest)), None)
    if not match:
        newest.attempts += 1
        if newest.attempts >= CODE_MAX_ATTEMPTS:
            _expire(rows)  # too many guesses: every live code stops working, a fresh one must be sent
            return "locked"
        db.commit()
        return "wrong"
    _expire(rows)
    return "ok"


def _expire(rows):
    now = utcnow()
    for r in rows:
        r.used_at = now
    db.commit()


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
    apply_plan_grant(user)
    db.commit()


def apply_plan_grant(user):
    """Give the plan listed for this email in PLAN_GRANTS (to test paid features without paying)."""
    plan = Config.PLAN_GRANTS.get(user.email.lower())
    if not plan:
        return
    from . import plans
    ws = db.get(Workspace, user.current_workspace_id) if user.current_workspace_id else None
    if ws and plan in plans.PLANS and ws.plan != plan:
        ws.plan, ws.comped = plan, plan != "free"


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


# ---------- who goes where ----------

def is_admin_email(user):
    return bool(user) and user.email.lower() in Config.ADMIN_EMAILS


def is_admin(user):
    return is_admin_email(user) and user.email_verified_at is not None


def needs_verification(user):
    return bool(user) and Config.REQUIRE_EMAIL_VERIFICATION and user.email_verified_at is None


def home_for(user, next_url=None):
    """Where a signed-in person belongs: confirm email first, then the admin panel or the app."""
    if needs_verification(user):
        return "/verify-email"
    if is_admin_email(user):
        return "/admin/"
    if next_url and not next_url.startswith(("/admin", "/verify-email", "/login", "/signup", "/signout", "/reset")):
        return next_url
    return "/app"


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
    """The app itself: signed in, email confirmed, and not the admin-only account."""
    @wraps(view)
    @login_required
    def wrapper(*a, **kw):
        user = current_user()
        api = request.path.startswith("/api/")
        if needs_verification(user):
            if api:
                return jsonify({"error": "Confirm your email first.", "verify": True, "redirect": "/verify-email"}), 403
            return redirect("/verify-email")
        if is_admin_email(user):
            if api:
                return jsonify({"error": "The admin account can only use the admin panel.", "redirect": "/admin/"}), 403
            return redirect("/admin/")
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
        if needs_verification(user):
            return redirect("/verify-email")
        if not is_admin(user):
            from flask import render_template
            body = (f"You're signed in as {user.email}, which isn't the admin account. "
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
