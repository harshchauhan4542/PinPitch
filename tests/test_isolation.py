"""One customer must never see or change another customer's data."""
from web import jobs


def _run_search(client, **body):
    r = client.json("POST", "/api/searches", {"category": "gyms", "areas": "Bhiwani", "wanted": 3, **body})
    assert r.status_code == 200, r.json
    jobs.run(r.json["id"])
    return r.json["id"]


def test_workspaces_are_isolated(make_client, mock_google):
    a, b = make_client(), make_client()
    a.signup("a@example.com")
    b.signup("b@example.com")
    a.verify()
    sid = _run_search(a)
    leads = a.json("GET", f"/api/leads?search={sid}").json["leads"]
    assert len(leads) == 3
    lead_id = leads[0]["id"]

    assert b.json("GET", "/api/leads").json["leads"] == []
    assert b.json("GET", f"/api/leads/{lead_id}").status_code == 404
    assert b.json("PATCH", f"/api/leads/{lead_id}", {"notes": "pwned"}).status_code == 404
    assert b.json("POST", f"/api/leads/{lead_id}/mark", {"action": "no"}).status_code == 400
    b.json("DELETE", f"/api/leads/{lead_id}")
    assert b.json("GET", f"/api/searches/{sid}").status_code == 404
    assert b.json("DELETE", f"/api/searches/{sid}").status_code == 404
    assert b.json("GET", "/api/history").json["searches"] == []
    assert b.json("GET", f"/api/leads?search={sid}").json["leads"] == []
    export = b.get(f"/api/export?search={sid}")
    assert export.status_code == 200 and b"Business p0" not in export.data

    # A's data is untouched
    lead = a.json("GET", f"/api/leads/{lead_id}").json
    assert lead["notes"] == "" and lead["status"] == "new"
    assert "workspace_id" not in lead


def test_google_cache_and_duplicates_are_per_workspace(make_client, mock_google):
    from conftest import fake_places
    mock_google["results"] = fake_places(3)  # exactly what one search asks for
    a, b = make_client(), make_client()
    a.signup("a@example.com")
    b.signup("b@example.com")
    a.verify()
    _run_search(a)
    calls_after_a = mock_google["calls"]
    _run_search(b)
    # B searching the same thing gets its own Google call and its own copy of the leads
    assert mock_google["calls"] > calls_after_a
    assert len(b.json("GET", "/api/leads").json["leads"]) == 3
    # A repeating the search reads A's saved results for the same query (no new Google call for it)
    # and finds no new businesses, because they're all already in A's list.
    sid = _run_search(a)
    s = a.json("GET", f"/api/searches/{sid}").json
    assert s["new_leads"] == 0 and s["duplicates"] >= 3
    assert any("gyms in Bhiwani\", page 1 (saved results)" in line["msg"] for line in s["log"])


def test_cancel_only_affects_own_searches(make_client, mock_google):
    a, b = make_client(), make_client()
    a.signup("a@example.com")
    b.signup("b@example.com")
    a.verify()
    sid = a.json("POST", "/api/searches", {"category": "gyms", "areas": "Bhiwani", "wanted": 3}).json["id"]
    assert b.json("POST", "/api/searches/cancel", {"id": sid}).json["cancelled"] is False
    assert b.json("POST", "/api/searches/cancel", {}).json["cancelled"] is False
    jobs.run(sid)
    assert a.json("GET", f"/api/searches/{sid}").json["status"] == "done"


def test_team_member_shares_workspace_but_not_billing(make_client, mock_google):
    from conftest import SENT_MAIL
    from web.database import db
    from web.models import Workspace

    owner, mate = make_client(), make_client()
    owner.signup("owner@example.com")
    ws = db.query(Workspace).one()
    ws.plan = "agency"
    db.commit()
    assert owner.json("POST", "/api/team/invite", {"email": "mate@example.com"}).status_code == 200
    import re
    token = re.search(r"/invite/(\S+)", SENT_MAIL[-1][3]).group(1)
    mate.page(f"/invite/{token}")
    mate.signup("mate@example.com")
    me = mate.json("GET", "/api/me").json
    assert me["workspace"]["id"] == ws.id and me["workspace"]["role"] == "member"
    assert me["user"]["verified"] is True  # accepted a link sent to their inbox
    assert len(me["workspaces"]) == 2  # their own + the shared one
    assert mate.json("POST", "/api/billing/checkout", {"plan": "pro"}).status_code == 403
    assert mate.json("POST", "/api/team/invite", {"email": "x@example.com"}).status_code == 403
    assert mate.json("DELETE", f"/api/team/members/{me['user']['id']}").status_code == 200  # can leave


def test_invite_respects_seats(client):
    client.signup("owner@example.com")
    r = client.json("POST", "/api/team/invite", {"email": "mate@example.com"})
    assert r.status_code == 402  # Free has 1 seat
