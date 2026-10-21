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


def test_google_results_are_shared_but_leads_are_per_workspace(make_client, mock_google):
    from conftest import fake_places
    mock_google["results"] = fake_places(3)  # exactly what one search asks for
    a, b = make_client(), make_client()
    a.signup("a@example.com")
    b.signup("b@example.com")
    a.verify()
    _run_search(a)
    calls_after_a = mock_google["calls"]
    _run_search(b)
    # B searching the same thing reuses A's Google result (no new call, B's lookups untouched)
    # but gets its own copy of the leads.
    assert mock_google["calls"] == calls_after_a
    assert b.json("GET", "/api/billing").json["usage"]["lookups_used"] == 0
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


def test_expired_shared_results_are_fetched_again(make_client, mock_google):
    from datetime import timedelta

    from web.config import Config
    from web.database import db, utcnow
    from web.models import CachedQuery
    a = make_client()
    a.signup("a@example.com")
    _run_search(a)
    calls = mock_google["calls"]
    db.remove()
    for row in db.query(CachedQuery).all():
        row.fetched_at = utcnow() - timedelta(days=Config.PLACES_CACHE_DAYS + 1)
    db.commit()
    _run_search(a)
    assert mock_google["calls"] > calls
