"""Sign in / sign up with Google (OpenID Connect, authorization-code flow with PKCE).

Free and unlimited. Shown only when GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET are set.
Accounts are matched by Google's account id, or linked by email when Google says the email is verified.
"""
import base64
import hashlib
import logging
import secrets
from urllib.parse import urlencode

import requests
from flask import Blueprint, abort, flash, redirect, request, session
from sqlalchemy import func, select

from .. import mailer
from ..config import Config
from ..database import db, utcnow
from ..models import User
from ..security import client_ip, current_user, home_for, limited, login_user
from .auth import create_account, safe_next

log = logging.getLogger("google")
bp = Blueprint("google", __name__)
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"


def enabled():
    return bool(Config.GOOGLE_CLIENT_ID and Config.GOOGLE_CLIENT_SECRET)


def redirect_uri():
    return f"{Config.APP_URL}/auth/google/callback"


def verify_id_token(token):
    """Check Google's signature, audience, issuer and expiry. Returns the token's claims."""
    from google.auth.transport import requests as google_requests
    from google.oauth2 import id_token
    return id_token.verify_oauth2_token(token, google_requests.Request(), Config.GOOGLE_CLIENT_ID)


def exchange_code(code, verifier):
    resp = requests.post(TOKEN_URL, timeout=15, data={
        "code": code, "client_id": Config.GOOGLE_CLIENT_ID, "client_secret": Config.GOOGLE_CLIENT_SECRET,
        "redirect_uri": redirect_uri(), "grant_type": "authorization_code", "code_verifier": verifier,
    })
    if resp.status_code != 200:
        log.warning("google token exchange failed: %s %s", resp.status_code, resp.text[:300])
        return None
    return resp.json().get("id_token")


def _fail(message):
    flash(message, "error")
    return redirect("/login")


@bp.get("/auth/google")
def start():
    if not enabled():
        abort(404)
    if current_user():
        return redirect(home_for(current_user()))
    if limited(f"google-start:{client_ip()}", 30, 600):
        return _fail("Too many sign-in attempts. Wait a few minutes and try again.")
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    session["google"] = {"state": secrets.token_urlsafe(24), "nonce": secrets.token_urlsafe(24), "verifier": verifier,
                         "next": safe_next(request.args.get("next"))}
    params = {
        "client_id": Config.GOOGLE_CLIENT_ID, "redirect_uri": redirect_uri(), "response_type": "code",
        "scope": "openid email profile", "state": session["google"]["state"], "nonce": session["google"]["nonce"],
        "code_challenge": challenge, "code_challenge_method": "S256", "prompt": "select_account",
    }
    return redirect(f"{AUTH_URL}?{urlencode(params)}")


@bp.get("/auth/google/callback")
def callback():
    if not enabled():
        abort(404)
    saved = session.pop("google", None) or {}
    if request.args.get("error"):
        return _fail("Google sign-in was cancelled.")
    if not saved or not secrets.compare_digest(request.args.get("state", ""), saved.get("state", "")):
        return _fail("That sign-in link expired. Please try again.")
    token = exchange_code(request.args.get("code", ""), saved["verifier"])
    if not token:
        return _fail("Google sign-in didn't work. Please try again, or use your email and password.")
    try:
        claims = verify_id_token(token)
    except ValueError as e:
        log.warning("bad google id token: %s", e)
        return _fail("Google sign-in didn't work. Please try again.")
    if claims.get("nonce") != saved.get("nonce"):
        return _fail("That sign-in link expired. Please try again.")
    email = (claims.get("email") or "").strip().lower()
    if not email or not claims.get("email_verified"):
        return _fail("Your Google account's email isn't verified, so we can't use it to sign in.")

    sub = str(claims["sub"])
    user = db.scalar(select(User).where(User.google_sub == sub))
    new = False
    if not user:
        user = db.scalar(select(User).where(func.lower(User.email) == email))
        if user:
            user.google_sub = sub  # link: Google confirmed this person owns the email address
        else:
            user = create_account(name=claims.get("name") or email.split("@")[0], email=email, password=None)
            user.google_sub = sub
            new = True
    if not user.email_verified_at:
        user.email_verified_at = utcnow()
    db.commit()
    login_user(user)
    home = home_for(user, saved.get("next"))
    if new:
        mailer.welcome(user)
        if home == "/app":
            return redirect("/app#welcome")
    return redirect(home)
