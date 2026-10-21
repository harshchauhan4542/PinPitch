"""Continue with Google (Google is mocked) and the sign-in / sign-out pages."""
from urllib.parse import parse_qs, urlparse

import pytest

from web.config import Config
from web.database import db
from web.models import User, Workspace
from web.views import google_auth


@pytest.fixture()
def google(monkeypatch):
    monkeypatch.setattr(Config, "GOOGLE_CLIENT_ID", "client-123.apps.googleusercontent.com")
    monkeypatch.setattr(Config, "GOOGLE_CLIENT_SECRET", "secret")
    claims = {"sub": "g-1001", "email": "riya@gmail.com", "email_verified": True, "name": "Riya Sharma"}
    monkeypatch.setattr(google_auth, "exchange_code", lambda code, verifier: "id-token" if code == "good" else None)
    monkeypatch.setattr(google_auth, "verify_id_token", lambda token: dict(claims, nonce=pytest.nonce))
    return claims


def _sign_in_with_google(client, code="good", state=None):
    r = client.get("/auth/google")
    assert r.status_code == 302 and r.headers["Location"].startswith("https://accounts.google.com/")
    q = parse_qs(urlparse(r.headers["Location"]).query)
    assert q["code_challenge_method"] == ["S256"] and q["scope"] == ["openid email profile"]
    pytest.nonce = q["nonce"][0]
    return client.get(f"/auth/google/callback?code={code}&state={state or q['state'][0]}")


def test_google_button_only_when_configured(client, google, monkeypatch):
    assert b"Continue with Google" in client.get("/login").data
    assert b"Continue with Google" in client.get("/signup").data
    monkeypatch.setattr(Config, "GOOGLE_CLIENT_ID", "")
    assert b"Continue with Google" not in client.get("/login").data
    assert client.get("/auth/google").status_code == 404


def test_new_google_user_gets_private_verified_account(client, google):
    r = _sign_in_with_google(client)
    assert r.status_code == 302 and r.headers["Location"] == "/app#welcome"
    db.remove()
    user = db.query(User).filter_by(email="riya@gmail.com").one()
    assert user.google_sub == "g-1001" and user.email_verified_at is not None and user.has_password is False
    assert db.get(Workspace, user.current_workspace_id).owner_id == user.id
    client.page("/app")
    me = client.json("GET", "/api/me").json
    assert me["user"]["google"] is True and me["needs_verification"] is False
    # A Google-only account can't be signed into with a password
    other = type(client)(client.c.application)
    r = other.form("/login", {"email": "riya@gmail.com", "password": "anything-at-all"})
    assert r.status_code == 401 and b"signs in with Google" in r.data


def test_google_links_to_existing_email_account(client, make_client, google):
    client.signup("riya@gmail.com", name="Riya")
    c = make_client()
    r = _sign_in_with_google(c)
    assert r.status_code == 302 and r.headers["Location"] == "/app"
    db.remove()
    assert db.query(User).count() == 1
    user = db.query(User).one()
    assert user.google_sub == "g-1001" and user.has_password is True and user.email_verified_at is not None


def test_google_rejects_forged_or_bad_responses(client, google, monkeypatch):
    r = _sign_in_with_google(client, state="forged")
    assert r.headers["Location"] == "/login"
    r = _sign_in_with_google(client, code="bad")
    assert r.headers["Location"] == "/login"
    monkeypatch.setattr(google_auth, "verify_id_token", lambda token: dict(google, nonce="replayed"))
    r = _sign_in_with_google(client)
    assert r.headers["Location"] == "/login"
    monkeypatch.setattr(google_auth, "verify_id_token", lambda token: dict(google, nonce=pytest.nonce, email_verified=False))
    r = _sign_in_with_google(client)
    assert r.headers["Location"] == "/login"
    db.remove()
    assert db.query(User).count() == 0


def test_signout_page_and_signin_alias(client):
    assert client.get("/signout").headers["Location"].endswith("/login")  # not signed in
    assert client.get("/signin").headers["Location"].endswith("/login")
    client.signup("a@example.com")
    page = client.page("/signout")
    assert page.status_code == 200 and b"a@example.com" in page.data
    r = client.c.post("/signout", data={"csrf_token": client.csrf})
    assert r.status_code == 302 and client.json("GET", "/api/me").status_code == 401


def test_google_only_user_deletes_account_by_typing_email(client, google):
    _sign_in_with_google(client)
    client.page("/app")
    assert client.json("POST", "/api/account/delete", {"password": "wrong@example.com"}).status_code == 403
    assert client.json("POST", "/api/account/delete", {"password": "riya@gmail.com"}).status_code == 200
