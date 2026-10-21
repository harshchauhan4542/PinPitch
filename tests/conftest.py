"""Test setup: a fresh SQLite database per test, no network, Google Places and Gemini mocked."""
import os
import re
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

_tmp = Path(tempfile.mkdtemp(prefix="oe-tests-"))
os.environ.update({
    "APP_ENV": "test",
    "DATABASE_URL": os.environ.get("TEST_DATABASE_URL") or f"sqlite:///{(_tmp / 'boot.db').as_posix()}",
    "SECRET_KEY": "test-secret-key-test-secret-key-0123456789",
    "GOOGLE_PLACES_KEY": "test-places-key",
    "GEMINI_KEY": "",
    "MAIL_PROVIDER": "console",
    "JOB_MODE": "test",
    "RAZORPAY_KEY_ID": "rzp_test_key",
    "RAZORPAY_KEY_SECRET": "rzp_test_secret",
    "RAZORPAY_WEBHOOK_SECRET": "whsec_test",
    "RAZORPAY_PLAN_SOLO_MONTHLY": "plan_solo_m",
    "ADMIN_EMAILS": "admin@example.com",
    "PLATFORM_MONTHLY_PLACES_CAP": "900",
})

from web.config import Config  # noqa: E402

for k in ("GOOGLE_PLACES_KEY", "GEMINI_KEY", "MAIL_PROVIDER", "JOB_MODE", "RAZORPAY_KEY_ID", "RAZORPAY_KEY_SECRET",
          "RAZORPAY_WEBHOOK_SECRET", "SECRET_KEY"):
    setattr(Config, k, os.environ[k])
Config.ADMIN_EMAILS = ["admin@example.com"]
Config.RAZORPAY_PLAN_IDS = {("solo", "monthly"): "plan_solo_m", ("solo", "yearly"): ""}

from web import create_app, database  # noqa: E402
from web.database import Base  # noqa: E402

SENT_MAIL = []


def last_code(email):
    """The 6-digit code in the most recent email sent to this address."""
    for to, subject, html, text in reversed(SENT_MAIL):
        if to == email and subject[:6].isdigit():
            return subject[:6]
    raise AssertionError(f"no code emailed to {email}")


@pytest.fixture()
def app(tmp_path, monkeypatch):
    url = os.environ.get("TEST_DATABASE_URL") or f"sqlite:///{(tmp_path / 'test.db').as_posix()}"
    eng = database.reconfigure(url)
    if url.startswith("postgres"):
        Base.metadata.drop_all(eng)
    from web import mailer
    SENT_MAIL.clear()
    monkeypatch.setattr(mailer, "send", lambda *a: SENT_MAIL.append(a) or True)
    from web import jobs
    monkeypatch.setattr(jobs, "enqueue", lambda *a, **k: None)  # tests run jobs explicitly
    application = create_app(testing=True)
    yield application
    database.db.remove()
    if url.startswith("postgres"):
        Base.metadata.drop_all(eng)


class Client:
    """Test client that keeps the CSRF token like the browser does."""

    def __init__(self, app):
        self.c = app.test_client()
        self.csrf = ""

    def page(self, path):
        r = self.c.get(path)
        m = re.search(rb'name="csrf_token" value="([^"]+)"', r.data) or re.search(rb'name="csrf-token" content="([^"]+)"', r.data)
        if m:
            self.csrf = m.group(1).decode()
        return r

    def form(self, path, data):
        if path.startswith(("/signup", "/login", "/forgot")):
            self.page(path.split("?")[0])
        else:  # a signed-in page carries the current token (it rotates at sign-in)
            r = self.page("/app")
            if r.status_code != 200:
                self.page("/login")
        return self.c.post(path, data={**data, "csrf_token": self.csrf})

    def get(self, path):
        return self.c.get(path)

    def json(self, method, path, body=None):
        return self.c.open(path, method=method, json=body, headers={"X-CSRF-Token": self.csrf})

    def signup(self, email, name="Test User", password="correct-horse-9", confirm=True):
        r = self.form("/signup", {"name": name, "email": email, "password": password, "terms": "1"})
        assert r.status_code == 302 and r.headers["Location"] == "/verify-email", r.data[:400]
        if confirm:
            r = self.enter_code(email)
            assert r.status_code == 302, r.data[:400]
            self.page("/admin/" if r.headers["Location"].startswith("/admin") else "/app")
        else:
            self.page("/verify-email")
        return r

    def enter_code(self, email, path="/verify-email", **extra):
        code = last_code(email)
        self.page(path)
        return self.c.post(path, data={"code": code, "csrf_token": self.csrf, **extra})

    def verify(self):
        from web.database import db
        from web.models import User
        from web.database import utcnow
        db.remove()
        for u in db.query(User).all():
            if u.email_verified_at is None:
                u.email_verified_at = utcnow()
        db.commit()


@pytest.fixture()
def client(app):
    return Client(app)


@pytest.fixture()
def make_client(app):
    return lambda: Client(app)


def fake_places(n=5, prefix="p", phone_start=9876500000, website=""):
    return [{
        "id": f"{prefix}{i}",
        "displayName": {"text": f"Business {prefix}{i}"},
        "formattedAddress": f"{i} Main Road, Bhiwani, Haryana 127021, India",
        "internationalPhoneNumber": f"+91 {phone_start + i}",
        "websiteUri": website,
        "rating": 4.5, "userRatingCount": 40 + i,
        "businessStatus": "OPERATIONAL",
        "googleMapsUri": f"https://maps.google.com/?cid={i}",
        "primaryTypeDisplayName": {"text": "Gym"},
        "location": {"latitude": 28.79 + i * 0.001, "longitude": 76.13},
    } for i in range(n)]


@pytest.fixture()
def mock_google(monkeypatch):
    """Replace the Google Places HTTP call; counts calls so tests can check caps and caching."""
    from engine import places

    state = {"calls": 0, "results": fake_places()}

    class Resp:
        status_code = 200

        def __init__(self, data):
            self._data = data

        def json(self):
            return self._data

    def fake_post(url, json=None, headers=None, timeout=None):
        state["calls"] += 1
        return Resp({"places": state["results"]})

    monkeypatch.setattr(places.requests, "post", fake_post)
    monkeypatch.setattr(places.time, "sleep", lambda s: None)
    from engine import audit
    monkeypatch.setattr(audit, "audit", lambda url: {
        "site_type": "none" if not url else "weak", "issues": [] if not url else ["no HTTPS", "no WhatsApp button"],
        "tech_notes": [], "platform": "", "final_url": url or "", "load_ms": None, "needs_check": False})
    return state
