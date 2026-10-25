"""Sign up with an email code, sign in, sign out, password reset with a code, and where each person lands."""
import re
from datetime import timedelta

from conftest import SENT_MAIL, last_code

from web.config import Config
from web.database import db, utcnow
from web.models import Membership, Token, User, Workspace


def _signup_form(client, email, password="correct-horse-9", name="Test User"):
    return client.form("/signup", {"name": name, "email": email, "password": password, "terms": "1"})


# ---------- sign up + email code ----------

def test_signup_needs_the_emailed_code_before_the_app(client):
    r = _signup_form(client, "riya@example.com", name="Riya Sharma")
    assert r.status_code == 302 and r.headers["Location"] == "/verify-email"
    to, subject, html, text = SENT_MAIL[-1]
    assert to == "riya@example.com" and subject.endswith("is your Pinpitch code") and subject[:6].isdigit()
    assert subject[:6] in html and subject[:6] in text and "/static/logo.png" in html and "<" not in text
    # Not confirmed yet: the app and its data are closed
    assert client.get("/app").headers["Location"] == "/verify-email"
    client.page("/verify-email")
    r = client.json("GET", "/api/me")
    assert r.status_code == 403 and r.json["redirect"] == "/verify-email"
    # Correct code opens the app, starting with onboarding
    r = client.enter_code("riya@example.com")
    assert r.status_code == 302 and r.headers["Location"] == "/app#welcome"
    assert SENT_MAIL[-1][1].startswith("You're all set")
    user = db.query(User).filter_by(email="riya@example.com").one()
    ws = db.get(Workspace, user.current_workspace_id)
    assert user.email_verified_at and ws.owner_id == user.id and ws.plan == "free"
    assert db.query(Membership).filter_by(user_id=user.id, role="owner").count() == 1
    client.page("/app")
    assert client.json("GET", "/api/me").status_code == 200


def test_wrong_codes_expiry_and_lockout(client):
    _signup_form(client, "a@example.com")
    client.page("/verify-email")
    good = last_code("a@example.com")
    bad = "000000" if good != "000000" else "111111"
    r = client.c.post("/verify-email", data={"code": bad, "csrf_token": client.csrf})
    assert r.status_code == 400 and b"That code isn" in r.data
    for _ in range(4):
        client.c.post("/verify-email", data={"code": bad, "csrf_token": client.csrf})
    # 5 wrong tries: that code is dead, a fresh one was emailed, and the old good code no longer works
    r = client.c.post("/verify-email", data={"code": good, "csrf_token": client.csrf})
    assert r.status_code == 400
    r = client.enter_code("a@example.com")
    assert r.status_code == 302 and r.headers["Location"] == "/app#welcome"


def test_expired_code_sends_a_new_one(client):
    _signup_form(client, "a@example.com")
    old = last_code("a@example.com")
    row = db.query(Token).filter_by(purpose="verify").one()
    row.expires_at = utcnow() - timedelta(minutes=1)
    db.commit()
    client.page("/verify-email")
    r = client.c.post("/verify-email", data={"code": old, "csrf_token": client.csrf})
    assert r.status_code == 400 and b"expired" in r.data
    assert client.enter_code("a@example.com").status_code == 302


def test_resend_waits_a_minute_between_codes(client):
    _signup_form(client, "a@example.com")
    client.page("/verify-email")
    r = client.c.post("/verify-email/resend", data={"csrf_token": client.csrf})
    assert r.status_code == 429 and b"wait" in r.data
    row = db.query(Token).filter_by(purpose="verify").one()
    row.created_at = utcnow() - timedelta(minutes=2)
    db.commit()
    sent = len(SENT_MAIL)
    r = client.c.post("/verify-email/resend", data={"csrf_token": client.csrf})
    assert r.status_code == 302 and len(SENT_MAIL) == sent + 1


def test_unconfirmed_user_signing_in_again_is_asked_for_a_code(client, make_client):
    _signup_form(client, "a@example.com")
    row = db.query(Token).filter_by(purpose="verify").one()
    row.created_at = utcnow() - timedelta(minutes=5)
    db.commit()
    c = make_client()
    sent = len(SENT_MAIL)
    r = c.form("/login", {"email": "a@example.com", "password": "correct-horse-9"})
    assert r.headers["Location"] == "/verify-email" and len(SENT_MAIL) == sent + 1  # fresh code
    assert c.enter_code("a@example.com").status_code == 302


def test_signup_rejects_duplicates_weak_passwords_and_disposable_email(client, make_client):
    client.signup("a@example.com")
    other = make_client()
    assert b"already exists" in _signup_form(other, "A@Example.com").data
    assert b"8 characters" in _signup_form(other, "b@example.com", password="short").data
    assert _signup_form(other, "b@mailinator.com").status_code == 400
    r = other.form("/signup", {"name": "X", "email": "b@example.com", "password": "correct-horse-9"})
    assert r.status_code == 400 and b"Terms" in r.data


def test_signup_works_even_if_email_fails(client, monkeypatch):
    from web import mailer
    monkeypatch.setattr(mailer, "send", lambda *a: False)
    r = _signup_form(client, "a@example.com")
    assert r.headers["Location"] == "/verify-email"
    page = client.page("/verify-email")
    assert b"couldn" in page.data or b"Check your email" in page.data


# ---------- sign in / sign out ----------

def test_login_logout_and_lockout(client, make_client):
    client.signup("a@example.com")
    c = make_client()
    assert c.form("/login", {"email": "a@example.com", "password": "wrong-password"}).status_code == 401
    r = c.form("/login", {"email": "a@example.com", "password": "correct-horse-9", "next": "/app"})
    assert r.status_code == 302 and r.headers["Location"] == "/app"
    assert c.get("/login").headers["Location"] == "/app"     # already signed in
    assert c.get("/signup").headers["Location"] == "/app"
    page = c.page("/signout")
    assert b"a@example.com" in page.data
    r = c.c.post("/signout", data={"csrf_token": c.csrf})
    assert r.headers["Location"].endswith("/login") and c.json("GET", "/api/me").status_code == 401
    assert c.get("/app").headers["Location"].startswith("/login?next=/app")
    for _ in range(8):
        c.form("/login", {"email": "a@example.com", "password": "nope-nope-nope"})
    db.remove()
    assert db.query(User).filter_by(email="a@example.com").one().locked_until is not None
    assert c.form("/login", {"email": "a@example.com", "password": "correct-horse-9"}).status_code == 429


def test_login_redirect_cannot_leave_the_site(client, make_client):
    client.signup("a@example.com")
    c = make_client()
    for evil in ("//evil.com", "https://evil.com", "/\\evil.com"):
        r = c.form("/login", {"email": "a@example.com", "password": "correct-horse-9", "next": evil})
        assert r.headers["Location"] == "/app"
        c.page("/signout")
        c.c.post("/signout", data={"csrf_token": c.csrf})


def test_api_requires_csrf_token(client):
    client.signup("a@example.com")
    assert client.c.post("/api/settings", json={"my_name": "Hacker"}).status_code == 403
    assert client.json("POST", "/api/settings", {"my_name": "Riya"}).status_code == 200


# ---------- forgot password with a code ----------

def test_password_reset_with_code(client, make_client):
    client.signup("a@example.com")
    c = make_client()
    r = c.form("/forgot", {"email": "a@example.com"})
    assert r.headers["Location"] == "/reset" and SENT_MAIL[-1][1].endswith("password reset code")
    c.page("/reset")
    bad = c.c.post("/reset", data={"code": "999999" if last_code("a@example.com") != "999999" else "888888",
                                    "password": "brand-new-pass-1", "csrf_token": c.csrf})
    assert bad.status_code == 400
    r = c.enter_code("a@example.com", path="/reset", password="brand-new-pass-1")
    assert r.status_code == 302 and r.headers["Location"] == "/app"
    assert SENT_MAIL[-1][1].endswith("password was changed")
    assert client.json("GET", "/api/me").status_code == 401  # other sessions signed out
    d = make_client()
    assert d.form("/login", {"email": "a@example.com", "password": "brand-new-pass-1"}).status_code == 302


def test_forgot_password_does_not_reveal_accounts(make_client):
    c = make_client()
    r = c.form("/forgot", {"email": "nobody@example.com"})
    assert r.headers["Location"] == "/reset" and not SENT_MAIL
    page = c.page("/reset")
    assert b"If an account exists" in page.data
    r = c.c.post("/reset", data={"code": "123456", "password": "brand-new-pass-1", "csrf_token": c.csrf})
    assert r.status_code == 400 and b"That code isn" in r.data


def test_reset_page_without_starting_goes_to_forgot(make_client):
    assert make_client().get("/reset").headers["Location"].endswith("/forgot")


# ---------- admin-only account and plan grants ----------

def test_admin_account_can_only_use_the_admin_panel(make_client):
    admin = make_client()
    r = admin.signup("admin@example.com")
    assert r.headers["Location"] == "/admin/"
    assert admin.get("/app").headers["Location"] == "/admin/"
    r = admin.json("GET", "/api/status")
    assert r.status_code == 403 and r.json["redirect"] == "/admin/"
    assert admin.json("POST", "/api/searches", {"category": "gyms", "areas": "X"}).status_code == 403
    assert admin.get("/admin/").status_code == 200
    for name in ("verify", "welcome", "reset", "password_changed"):
        assert b"logo.png" in admin.get(f"/admin/emails/{name}").data
    other = make_client()
    other.form("/login", {"email": "admin@example.com", "password": "correct-horse-9"})
    assert other.get("/login").headers["Location"] == "/admin/"


def test_regular_users_cannot_open_the_admin_panel(client):
    client.signup("someone@example.com")
    r = client.get("/admin/")
    assert r.status_code == 403 and b"Admins only" in r.data


def test_plan_grant_gives_solo(make_client, monkeypatch):
    monkeypatch.setattr(Config, "PLAN_GRANTS", {"tester@example.com": "solo"})
    c = make_client()
    c.signup("tester@example.com")
    me = c.json("GET", "/api/me").json
    assert me["plan"]["id"] == "solo" and me["plan"]["leads"] == 120
    db.remove()
    assert db.query(Workspace).one().comped is True


def test_an_earlier_code_still_works_after_a_new_one_is_sent(client):
    _signup_form(client, "a@example.com")
    first = last_code("a@example.com")
    row = db.query(Token).filter_by(purpose="verify").one()
    row.created_at = utcnow() - timedelta(minutes=2)
    db.commit()
    client.page("/verify-email")
    assert client.c.post("/verify-email/resend", data={"csrf_token": client.csrf}).status_code == 302
    # The first email arrived late and the person types its code: it still works, once.
    r = client.c.post("/verify-email", data={"code": first, "csrf_token": client.csrf})
    assert r.status_code == 302 and r.headers["Location"] == "/app#welcome"
    assert db.query(Token).filter_by(purpose="verify", used_at=None).count() == 0


def test_failed_reset_email_is_reported(client, monkeypatch):
    client.signup("a@example.com")
    from web import mailer
    monkeypatch.setattr(mailer, "send", lambda *a: False)
    c = client.c
    c.post("/signout", data={"csrf_token": client.csrf})
    page = c.get("/forgot")

    token = re.search(rb'name="csrf_token" value="([^"]+)"', page.data).group(1).decode()
    r = c.post("/forgot", data={"email": "a@example.com", "csrf_token": token})
    assert r.status_code == 502 and b"couldn" in r.data


def test_mailer_retries_a_failed_send(monkeypatch):
    from web import mailer
    calls = []

    def flaky(*a):
        calls.append(a)
        if len(calls) < 2:
            raise OSError("connection reset")

    monkeypatch.setattr(Config, "MAIL_PROVIDER", "smtp")
    monkeypatch.setattr(mailer, "_send_smtp", flaky)
    monkeypatch.setattr(mailer.time, "sleep", lambda s: None)
    assert mailer.send("a@example.com", "s", "<p>h</p>", "t") is True and len(calls) == 2
