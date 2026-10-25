"""Razorpay subscriptions.

Flow: the owner picks a plan -> we create a Razorpay subscription -> Razorpay Checkout collects
the mandate (UPI Autopay, card or e-mandate) -> we verify the checkout signature -> webhooks
keep the plan in sync for renewals, failed payments, plan changes and cancellations.
"""
import hashlib
import hmac
import json
import logging
from datetime import datetime, timezone

import requests
from flask import Blueprint, jsonify, request
from sqlalchemy import select

from . import plans
from .config import Config
from .database import db
from .models import BillingEvent, Subscription, Workspace
from .repo import WorkspaceRepo, iso
from .security import current_user, current_workspace, owner_required, workspace_required

log = logging.getLogger("billing")
bp = Blueprint("billing", __name__)
API = "https://api.razorpay.com/v1"
LIVE_STATUSES = ("authenticated", "active", "pending")
ENDED_STATUSES = ("halted", "cancelled", "completed", "expired")


class BillingError(Exception):
    pass


# ---------- Razorpay API ----------

def _rzp(method, path, payload=None):
    if not Config.billing_enabled():
        raise BillingError("Payments aren't set up yet. Please contact support to upgrade.")
    try:
        resp = requests.request(method, API + path, json=payload, timeout=20,
                                auth=(Config.RAZORPAY_KEY_ID, Config.RAZORPAY_KEY_SECRET))
    except requests.RequestException as e:
        raise BillingError("Couldn't reach the payment provider. Please try again.") from e
    if resp.status_code >= 300:
        try:
            desc = resp.json().get("error", {}).get("description", "")
        except ValueError:
            desc = ""
        log.error("razorpay %s %s -> %s %s", method, path, resp.status_code, resp.text[:400])
        raise BillingError(desc or "The payment provider returned an error.")
    return resp.json()


def plan_id_for(plan, interval):
    pid = Config.RAZORPAY_PLAN_IDS.get((plan, interval))
    if not pid:
        raise BillingError(f"The {plans.get(plan).name} {interval} plan isn't available yet.")
    return pid


def plan_for_id(razorpay_plan_id):
    for (plan, interval), pid in Config.RAZORPAY_PLAN_IDS.items():
        if pid and pid == razorpay_plan_id:
            return plan, interval
    return None, None


def _ts(value):
    return datetime.fromtimestamp(int(value), tz=timezone.utc) if value else None


def verify_checkout_signature(payment_id, subscription_id, signature):
    expected = hmac.new(Config.RAZORPAY_KEY_SECRET.encode(), f"{payment_id}|{subscription_id}".encode(),
                        hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature or "")


def verify_webhook_signature(body, signature):
    if not Config.RAZORPAY_WEBHOOK_SECRET:
        return False
    expected = hmac.new(Config.RAZORPAY_WEBHOOK_SECRET.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature or "")


# ---------- state ----------

def live_subscription(workspace_id):
    return db.scalar(select(Subscription).where(
        Subscription.workspace_id == workspace_id, Subscription.status.in_(LIVE_STATUSES)
    ).order_by(Subscription.id.desc()).limit(1))


def sync_workspace_plan(ws):
    """The workspace's plan follows its live subscription; with none, it is Free."""
    sub = live_subscription(ws.id)
    if sub:
        ws.plan, ws.plan_interval, ws.comped = sub.plan, sub.interval, False
    elif ws.plan in plans.PAID and not ws.comped:
        ws.plan, ws.plan_interval = "free", "monthly"


def apply_entity(entity):
    """Update our copy of a Razorpay subscription entity and the workspace plan."""
    sub = db.scalar(select(Subscription).where(Subscription.provider_id == entity.get("id")))
    if not sub:
        ws_id = (entity.get("notes") or {}).get("workspace_id")
        if not ws_id or not db.get(Workspace, int(ws_id)):
            log.warning("webhook for unknown subscription %s", entity.get("id"))
            return None
        plan, interval = plan_for_id(entity.get("plan_id"))
        if not plan:
            return None
        sub = Subscription(workspace_id=int(ws_id), provider_id=entity["id"], plan=plan, interval=interval)
        db.add(sub)
    plan, interval = plan_for_id(entity.get("plan_id"))
    if plan:
        sub.plan, sub.interval = plan, interval
        if sub.pending_plan == plan:
            sub.pending_plan = ""
    sub.status = entity.get("status") or sub.status
    sub.current_start = _ts(entity.get("current_start")) or sub.current_start
    sub.current_end = _ts(entity.get("current_end")) or sub.current_end
    if sub.status in ENDED_STATUSES:
        sub.cancel_at_period_end = False
    if entity.get("short_url"):
        sub.short_url = entity["short_url"]
    db.flush()
    ws = db.get(Workspace, sub.workspace_id)
    sync_workspace_plan(ws)
    db.commit()
    return sub


def summary(ws):
    sub = live_subscription(ws.id)
    repo = WorkspaceRepo(db, ws)
    plan = plans.for_workspace(ws)
    return {
        "plan": plans.as_dict(plan),
        "interval": ws.plan_interval,
        "billing_enabled": Config.billing_enabled(),
        "subscription": None if not sub else {
            "status": sub.status, "plan": sub.plan, "interval": sub.interval,
            "current_end": iso(sub.current_end), "cancel_at_period_end": sub.cancel_at_period_end,
            "pending_plan": sub.pending_plan,
        },
        "usage": repo.usage_summary(),
        "plans": [plans.as_dict(plans.PLANS[k]) for k in plans.ORDER],
    }


# ---------- routes ----------

def _fail(msg, code=400):
    return jsonify({"error": msg}), code


@bp.get("/api/billing")
@workspace_required
def get_billing():
    ws, role = current_workspace()
    out = summary(ws)
    out["can_manage"] = role == "owner"
    return jsonify(out)


@bp.post("/api/billing/checkout")
@owner_required
def checkout():
    """Start a new subscription, or change the plan of the live one."""
    ws, _ = current_workspace()
    body = request.get_json(silent=True) or {}
    plan, interval = body.get("plan"), body.get("interval", "monthly")
    if plan not in plans.PAID or interval not in plans.INTERVALS:
        return _fail("Pick a paid plan.")
    try:
        sub = live_subscription(ws.id)
        if sub and sub.status in ("active", "authenticated"):
            if sub.plan == plan and sub.interval == interval:
                if sub.cancel_at_period_end:
                    return _fail("Your plan is set to end. Contact support to keep it, or choose it again after it ends.")
                return _fail("You're already on this plan.")
            upgrade = plans.rank(plan) > plans.rank(sub.plan) or (plan == sub.plan and interval == "yearly")
            entity = _rzp("PATCH", f"/subscriptions/{sub.provider_id}", {
                "plan_id": plan_id_for(plan, interval), "schedule_change_at": "now" if upgrade else "cycle_end",
                "customer_notify": 1,
            })
            if upgrade:
                apply_entity(entity)
                return jsonify({"changed": True, "billing": summary(ws)})
            sub.pending_plan = plan
            db.commit()
            return jsonify({"changed": True, "scheduled": True, "billing": summary(ws)})

        total = 120 if interval == "monthly" else 10  # mandate length in billing cycles
        entity = _rzp("POST", "/subscriptions", {
            "plan_id": plan_id_for(plan, interval), "total_count": total, "quantity": 1, "customer_notify": 1,
            "notes": {"workspace_id": str(ws.id), "plan": plan, "interval": interval},
        })
    except BillingError as e:
        return _fail(str(e), 502 if Config.billing_enabled() else 400)
    db.add(Subscription(workspace_id=ws.id, provider_id=entity["id"], plan=plan, interval=interval,
                        status=entity.get("status", "created"), short_url=entity.get("short_url", "")))
    db.commit()
    user = current_user()
    return jsonify({
        "key_id": Config.RAZORPAY_KEY_ID, "subscription_id": entity["id"], "brand": Config.BRAND,
        "description": f"{plans.get(plan).name} plan, billed {interval}",
        "prefill": {"name": user.name, "email": user.email},
    })


@bp.post("/api/billing/verify")
@owner_required
def verify():
    """Called by the browser after Razorpay Checkout succeeds. Webhooks confirm it independently."""
    ws, _ = current_workspace()
    body = request.get_json(silent=True) or {}
    sub_id = body.get("razorpay_subscription_id", "")
    sub = db.scalar(select(Subscription).where(Subscription.provider_id == sub_id, Subscription.workspace_id == ws.id))
    if not sub or not verify_checkout_signature(body.get("razorpay_payment_id", ""), sub_id,
                                                body.get("razorpay_signature", "")):
        return _fail("We couldn't confirm that payment. If money was taken, it will be matched automatically.")
    try:
        apply_entity(_rzp("GET", f"/subscriptions/{sub_id}"))
    except BillingError:
        sub.status = "authenticated"
        sync_workspace_plan(ws)
        db.commit()
    return jsonify({"ok": True, "billing": summary(ws)})


@bp.post("/api/billing/cancel")
@owner_required
def cancel():
    ws, _ = current_workspace()
    sub = live_subscription(ws.id)
    if not sub:
        return _fail("You don't have a paid plan to cancel.")
    try:
        _rzp("POST", f"/subscriptions/{sub.provider_id}/cancel", {"cancel_at_cycle_end": 1})
    except BillingError as e:
        return _fail(str(e), 502)
    sub.cancel_at_period_end = True
    db.commit()
    return jsonify({"ok": True, "billing": summary(ws)})


@bp.post("/billing/webhook")
def webhook():
    body = request.get_data()
    if not verify_webhook_signature(body, request.headers.get("X-Razorpay-Signature")):
        return _fail("bad signature", 400)
    try:
        event = json.loads(body)
    except ValueError:
        return _fail("bad body", 400)
    event_id = request.headers.get("X-Razorpay-Event-Id") or f"{event.get('event')}:{event.get('created_at')}"
    if db.get(BillingEvent, event_id):
        return jsonify({"ok": True, "duplicate": True})
    kind = event.get("event", "")
    entity = ((event.get("payload") or {}).get("subscription") or {}).get("entity")
    if kind.startswith("subscription.") and entity:
        apply_entity(entity)
    db.add(BillingEvent(id=event_id[:80], kind=kind[:60]))
    db.commit()
    log.info("webhook %s %s", kind, (entity or {}).get("id"))
    return jsonify({"ok": True})
