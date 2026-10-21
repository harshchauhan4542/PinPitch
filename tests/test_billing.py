"""Razorpay checkout, signature checks and webhooks (the Razorpay API itself is mocked)."""
import hashlib
import hmac
import json
import time

import pytest

from web import billing
from web.database import db
from web.models import Subscription, Workspace


@pytest.fixture()
def rzp(monkeypatch):
    calls = []

    def fake(method, path, payload=None):
        calls.append((method, path, payload))
        if method == "POST" and path == "/subscriptions":
            return {"id": "sub_123", "status": "created", "short_url": "https://rzp.io/x"}
        if method == "GET":
            return {"id": "sub_123", "status": "active", "plan_id": "plan_solo_m",
                    "current_start": int(time.time()), "current_end": int(time.time()) + 30 * 86400}
        if method == "PATCH":
            return {"id": "sub_123", "status": "active", "plan_id": payload["plan_id"]}
        return {"id": "sub_123", "status": "active"}

    monkeypatch.setattr(billing, "_rzp", fake)
    return calls


def _sig(payment_id, sub_id):
    return hmac.new(b"rzp_test_secret", f"{payment_id}|{sub_id}".encode(), hashlib.sha256).hexdigest()


def _webhook(client, event, entity, event_id="evt_1", secret=b"whsec_test"):
    body = json.dumps({"event": event, "payload": {"subscription": {"entity": entity}}}).encode()
    sig = hmac.new(secret, body, hashlib.sha256).hexdigest()
    return client.c.post("/billing/webhook", data=body, content_type="application/json",
                         headers={"X-Razorpay-Signature": sig, "X-Razorpay-Event-Id": event_id})


def test_checkout_verify_and_plan_activation(client, rzp):
    client.signup("a@example.com")
    r = client.json("POST", "/api/billing/checkout", {"plan": "solo", "interval": "monthly"})
    assert r.status_code == 200 and r.json["subscription_id"] == "sub_123" and r.json["key_id"] == "rzp_test_key"
    assert rzp[0][2]["plan_id"] == "plan_solo_m" and rzp[0][2]["notes"]["workspace_id"]

    bad = client.json("POST", "/api/billing/verify", {"razorpay_subscription_id": "sub_123",
                                                      "razorpay_payment_id": "pay_1", "razorpay_signature": "forged"})
    assert bad.status_code == 400
    assert db.query(Workspace).one().plan == "free"

    ok = client.json("POST", "/api/billing/verify", {"razorpay_subscription_id": "sub_123", "razorpay_payment_id": "pay_1",
                                                     "razorpay_signature": _sig("pay_1", "sub_123")})
    assert ok.status_code == 200
    db.remove()
    assert db.query(Workspace).one().plan == "solo"
    assert client.json("GET", "/api/me").json["plan"]["leads"] == 120


def test_unknown_or_yearly_unconfigured_plans_are_refused(client, rzp):
    client.signup("a@example.com")
    assert client.json("POST", "/api/billing/checkout", {"plan": "free"}).status_code == 400
    assert client.json("POST", "/api/billing/checkout", {"plan": "enterprise"}).status_code == 400
    r = client.json("POST", "/api/billing/checkout", {"plan": "pro", "interval": "yearly"})
    assert r.status_code == 502 and "isn't available" in r.json["error"]


def test_webhook_signature_idempotency_and_downgrade(client, rzp):
    client.signup("a@example.com")
    client.json("POST", "/api/billing/checkout", {"plan": "pro", "interval": "monthly"})
    ws_id = db.query(Workspace).one().id
    entity = {"id": "sub_123", "status": "active", "plan_id": "plan_pro_m", "notes": {"workspace_id": str(ws_id)},
              "current_start": int(time.time()), "current_end": int(time.time()) + 86400 * 30}

    assert _webhook(client, "subscription.activated", entity, secret=b"wrong").status_code == 400
    assert _webhook(client, "subscription.activated", entity).status_code == 200
    db.remove()
    assert db.get(Workspace, ws_id).plan == "pro"

    dup = _webhook(client, "subscription.activated", entity)
    assert dup.json["duplicate"] is True

    halted = dict(entity, status="halted")
    assert _webhook(client, "subscription.halted", halted, event_id="evt_2").status_code == 200
    db.remove()
    assert db.get(Workspace, ws_id).plan == "free"
    assert db.query(Subscription).one().status == "halted"


def test_upgrade_existing_subscription_and_cancel(client, rzp):
    client.signup("a@example.com")
    ws = db.query(Workspace).one()
    db.add(Subscription(workspace_id=ws.id, provider_id="sub_123", plan="solo", interval="monthly", status="active"))
    ws.plan = "solo"
    db.commit()
    r = client.json("POST", "/api/billing/checkout", {"plan": "pro", "interval": "monthly"})
    assert r.status_code == 200 and r.json["changed"] is True
    assert rzp[-1][0] == "PATCH" and rzp[-1][2]["schedule_change_at"] == "now"
    db.remove()
    assert db.query(Workspace).one().plan == "pro"

    r = client.json("POST", "/api/billing/cancel")
    assert r.status_code == 200 and r.json["billing"]["subscription"]["cancel_at_period_end"] is True
    assert rzp[-1][1] == "/subscriptions/sub_123/cancel"


def test_comped_plans_survive_webhooks(client, rzp):
    client.signup("a@example.com")
    ws = db.query(Workspace).one()
    ws.plan, ws.comped = "business", True
    db.commit()
    billing.sync_workspace_plan(ws)
    assert ws.plan == "business"


def test_payments_off_mode_shows_coming_soon(client, monkeypatch):
    from web.config import Config
    monkeypatch.setattr(Config, "RAZORPAY_KEY_ID", "")
    html = client.get("/pricing").data.decode()
    assert "Coming soon" in html and "Early access" in html and "Choose Pro" not in html
    client.signup("a@example.com")
    b = client.json("GET", "/api/billing").json
    assert b["billing_enabled"] is False
    r = client.json("POST", "/api/billing/checkout", {"plan": "pro", "interval": "monthly"})
    assert r.status_code == 400 and "aren't set up" in r.json["error"]
