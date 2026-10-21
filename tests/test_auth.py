import re

from conftest import SENT_MAIL

from web.database import db
from web.models import Membership, User, Workspace


def test_signup_creates_user_workspace_and_owner_membership(client):
    r = client.signup("riya@example.com", name="Riya Sharma")
    assert r.headers["Location"].endswith("/app#welcome")
    user = db.query(User).filter_by(email="riya@example.com").one()
    ws = db.get(Workspace, user.current_workspace_id)
    assert ws.plan == "free" and ws.owner_id == user.id
    assert ws.settings["my_name"] == "Riya Sharma"
    assert db.query(Membership).filter_by(user_id=user.id, workspace_id=ws.id, role="owner").count() == 1
    assert user.password_hash.startswith("scrypt:") and "correct-horse" not in user.password_hash
    assert SENT_MAIL and SENT_MAIL[0][0] == "riya@example.com"  # verification email


def test_signup_rejects_duplicates_weak_passwords_and_disposable_email(client, make_client):
    client.signup("a@example.com")
    other = make_client()
    r = other.form("/signup", {"name": "X", "email": "A@Example.com", "password": "correct-horse-9", "terms": "1"})
    assert r.status_code == 400 and b"already exists" in r.data
    r = other.form("/signup", {"name": "X", "email": "b@example.com", "password": "short", "terms": "1"})
    assert r.status_code == 400 and b"8 characters" in r.data
    r = other.form("/signup", {"name": "X", "email": "b@mailinator.com", "password": "correct-horse-9", "terms": "1"})
    assert r.status_code == 400
    r = other.form("/signup", {"name": "X", "email": "b@example.com", "password": "correct-horse-9"})
    assert r.status_code == 400 and b"Terms" in r.data


def test_login_logout_and_lockout(client, make_client):
    client.signup("a@example.com")
    c = make_client()
    r = c.form("/login", {"email": "a@example.com", "password": "wrong-password"})
    assert r.status_code == 401
    r = c.form("/login", {"email": "a@example.com", "password": "correct-horse-9", "next": "/app"})
    assert r.status_code == 302 and r.headers["Location"] == "/app"
    c.page("/app")
    assert c.json("GET", "/api/me").status_code == 200
    c.form("/logout", {})
    assert c.json("GET", "/api/me").status_code == 401
    # 8 wrong passwords lock the account for a while, even with the right one afterwards
    for _ in range(8):
        c.form("/login", {"email": "a@example.com", "password": "nope-nope-nope"})
    db.remove()
    assert db.query(User).filter_by(email="a@example.com").one().locked_until is not None
    r = c.form("/login", {"email": "a@example.com", "password": "correct-horse-9"})
    assert r.status_code == 429  # locked, and the per-email rate limit is also exhausted


def test_login_redirect_cannot_leave_the_site(client, make_client):
    client.signup("a@example.com")
    c = make_client()
    for evil in ("//evil.com", "https://evil.com", "/\\evil.com"):
        r = c.form("/login", {"email": "a@example.com", "password": "correct-horse-9", "next": evil})
        assert r.headers["Location"] == "/app"
        c.form("/logout", {})


def test_api_requires_csrf_token(client):
    client.signup("a@example.com")
    r = client.c.post("/api/settings", json={"my_name": "Hacker"})  # no X-CSRF-Token header
    assert r.status_code == 403
    assert client.json("POST", "/api/settings", {"my_name": "Riya"}).status_code == 200


def test_email_verification_and_password_reset(client, make_client):
    client.signup("a@example.com")
    url = SENT_MAIL[-1][3]
    token = re.search(r"/verify/([\w-]+)", url).group(1)
    assert client.get(f"/verify/{token}").status_code == 302
    assert db.query(User).filter_by(email="a@example.com").one().email_verified_at is not None
    assert client.get(f"/verify/{token}").status_code == 400  # one-time

    c = make_client()
    c.form("/forgot", {"email": "a@example.com"})
    reset_url = SENT_MAIL[-1][3]
    token = re.search(r"/reset/([\w-]+)", reset_url).group(1)
    c.page(f"/reset/{token}")
    r = c.c.post(f"/reset/{token}", data={"password": "brand-new-pass-1", "csrf_token": c.csrf})
    assert r.status_code == 302
    # old session is signed out everywhere, new password works
    assert client.json("GET", "/api/me").status_code == 401
    d = make_client()
    assert d.form("/login", {"email": "a@example.com", "password": "brand-new-pass-1"}).status_code == 302


def test_forgot_password_does_not_reveal_accounts(make_client):
    c = make_client()
    r = c.form("/forgot", {"email": "nobody@example.com"})
    assert r.status_code == 200 and b"If an account exists" in r.data
    assert not SENT_MAIL


def test_account_emails_are_branded_and_complete(client, make_client):
    import re as _re
    client.signup("riya@example.com", name="Riya Sharma")
    to, subject, html, text = SENT_MAIL[-1]
    assert to == "riya@example.com" and subject.startswith("Confirm your email")
    assert "/static/logo.png" in html and "Hi Riya" in html and "Confirm my email" in html
    token = _re.search(r"/verify/([\w-]+)", text).group(1)
    assert "<" not in text and "Hi Riya" in text  # readable plain-text copy

    client.get(f"/verify/{token}")
    assert SENT_MAIL[-1][1].startswith("You're all set")  # welcome email after confirming

    c = make_client()
    c.form("/forgot", {"email": "riya@example.com"})
    assert SENT_MAIL[-1][1].startswith("Reset your") and "/reset/" in SENT_MAIL[-1][3]

    r = client.json("POST", "/api/account/password", {"current": "correct-horse-9", "new": "another-pass-77"})
    assert r.status_code == 200 and SENT_MAIL[-1][1].endswith("password was changed")


def test_signup_still_works_when_email_sending_fails(client, monkeypatch):
    from web import mailer
    monkeypatch.setattr(mailer, "send", lambda *a: False)
    r = client.form("/signup", {"name": "A", "email": "a@example.com", "password": "correct-horse-9", "terms": "1"})
    assert r.status_code == 302
    client.page("/app")
    assert client.json("POST", "/verify/resend").status_code == 502


def test_admin_can_preview_emails(make_client):
    admin = make_client()
    admin.signup("admin@example.com")
    admin.verify()
    for name in ("verify", "welcome", "reset", "password_changed"):
        r = admin.get(f"/admin/emails/{name}")
        assert r.status_code == 200 and b"logo.png" in r.data
