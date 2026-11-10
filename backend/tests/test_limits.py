"""Plan limits are enforced on the server."""
from conftest import fake_places

from web import jobs, plans
from web.config import Config
from web.database import db
from web.models import PlatformUsage, Workspace
from web.repo import month_key


def _search(c, wanted=3, **kw):
    return c.json("POST", "/api/searches", {"category": "gyms", "areas": "Bhiwani", "wanted": wanted, **kw})


def test_unverified_users_cannot_search(client, mock_google):
    client.signup("a@example.com", confirm=False)
    r = _search(client)
    assert r.status_code == 403 and r.json["verify"] is True
    assert mock_google["calls"] == 0


def test_free_plan_caps_per_search_and_per_month(client, mock_google):
    client.signup("a@example.com")
    client.verify()
    mock_google["results"] = fake_places(20)
    r = _search(client, wanted=200)
    assert r.json["wanted"] == 10 and "10 per search" in r.json["note"]
    jobs.run(r.json["id"])
    assert client.json("GET", "/api/me").json["usage"]["leads_used"] == 10

    mock_google["results"] = fake_places(20, prefix="q", phone_start=9811100000)
    r = _search(client, wanted=40, category="cafes")
    assert r.json["wanted"] == 10
    jobs.run(r.json["id"])
    usage = client.json("GET", "/api/me").json["usage"]
    assert usage["leads_used"] == 20 and usage["leads_limit"] == 20

    r = _search(client, category="salons")
    assert r.status_code == 402 and r.json["upgrade"] is True


def test_one_search_at_a_time_on_free(client, mock_google):
    client.signup("a@example.com")
    client.verify()
    assert _search(client).status_code == 200
    assert _search(client, category="cafes").status_code == 409


def test_monthly_google_lookup_cap_per_workspace(client, mock_google):
    client.signup("a@example.com")
    client.verify()
    ws = db.query(Workspace).one()
    from web.models import Usage
    db.add(Usage(workspace_id=ws.id, period=month_key(), metric="places", count=plans.PLANS["free"].places_calls_month))
    db.commit()
    sid = _search(client).json["id"]
    jobs.run(sid)
    s = client.json("GET", f"/api/searches/{sid}").json
    assert s["status"] == "failed" and "Google lookups" in s["error"]
    assert mock_google["calls"] == 0


def test_platform_wide_google_cap_protects_the_bill(client, mock_google):
    client.signup("a@example.com")
    client.verify()
    db.add(PlatformUsage(period=month_key(), metric="places", count=Config.PLATFORM_MONTHLY_PLACES_CAP))
    db.commit()
    sid = _search(client).json["id"]
    jobs.run(sid)
    s = client.json("GET", f"/api/searches/{sid}").json
    assert s["status"] == "failed" and "paused for everyone" in s["error"]
    assert mock_google["calls"] == 0


def test_languages_are_gated_by_plan(client):
    client.signup("a@example.com")
    r = client.json("POST", "/api/settings", {"language": "Hinglish"})
    assert r.status_code == 400
    ws = db.query(Workspace).one()
    ws.plan = "solo"
    db.commit()
    assert client.json("POST", "/api/settings", {"language": "Hinglish"}).json["settings"]["language"] == "Hinglish"


def test_settings_are_validated(client):
    client.signup("a@example.com")
    s = client.json("POST", "/api/settings", {"daily_send_target": 99999, "business_hours": [22, 3],
                                               "portfolio_link": "mysite.in", "region_code": "in!!", "unknown": 1}).json["settings"]
    assert s["daily_send_target"] == 200 and s["business_hours"] == [22, 23]
    assert s["portfolio_link"] == "https://mysite.in" and s["region_code"] == "IN" and "unknown" not in s


def test_rewrite_limit(client, mock_google, monkeypatch):
    client.signup("a@example.com")
    client.verify()
    sid = _search(client).json["id"]
    jobs.run(sid)
    lead_id = client.json("GET", "/api/leads").json["leads"][0]["id"]
    from engine import drafter
    monkeypatch.setattr(drafter, "draft_message", lambda lead, s, use_gemini=True: ("Hello", "ai:test", ""))
    ws = db.query(Workspace).one()
    from web.models import Usage
    db.add(Usage(workspace_id=ws.id, period=month_key(), metric="rewrites", count=20))
    db.commit()
    r = client.json("POST", f"/api/leads/{lead_id}/redraft")
    assert r.status_code == 402


def test_admin_sets_custom_limits_for_one_user(client, make_client):
    from web.database import db
    from web.models import User, Workspace
    client.signup("someone@example.com")
    client.verify()
    other = make_client()
    other.signup("other@example.com")
    other.verify()
    ws = db.get(Workspace, db.query(User).filter_by(email="someone@example.com").one().current_workspace_id)

    admin = make_client()
    admin.signup("admin@example.com")
    admin.verify()
    assert b"Set limits" in admin.get("/admin/").data
    page = admin.get(f"/admin/workspaces/{ws.id}/limits")
    assert page.status_code == 200 and b"New leads per month" in page.data
    r = admin.form(f"/admin/workspaces/{ws.id}/limits",
                   {"leads": "500", "max_per_search": "999", "rewrites": "", "languages": "Hindi"})
    assert r.status_code == 302
    db.expire_all()
    assert db.get(Workspace, ws.id).limits == {"leads": 500, "max_per_search": 200, "languages": ["Hindi"]}

    plan = client.json("GET", "/api/me").json["plan"]
    assert plan["leads"] == 500 and plan["max_per_search"] == 200 and plan["custom"] is True
    assert plan["rewrites"] == 20 and plan["languages"] == ["Hindi"]  # blank kept the plan's value
    assert other.json("GET", "/api/me").json["plan"]["leads"] == 20  # nobody else changes

    # Customers can't reach it, and "Use plan limits again" clears the overrides
    assert client.form(f"/admin/workspaces/{ws.id}/limits", {"leads": "9999"}).status_code == 403
    admin.form(f"/admin/workspaces/{ws.id}/limits", {"action": "reset"})
    assert client.json("GET", "/api/me").json["plan"]["leads"] == 20
