"""Background jobs: resumable runs, cancel, duplicates and do-not-contact."""
import time

from conftest import fake_places

from engine import pipeline
from web import jobs
from web import workspace as wsmod
from web.database import db, session_scope
from web.models import Search, Workspace


def _create(client, wanted=3, **kw):
    client.verify()
    r = client.json("POST", "/api/searches", {"category": "gyms", "areas": "Bhiwani", "wanted": wanted, **kw})
    assert r.status_code == 200, r.json
    return r.json["id"]


def test_run_is_resumable_after_time_budget(client, mock_google, monkeypatch):
    client.signup("a@example.com")
    sid = _create(client, wanted=5)
    # First run: deadline already passed after finding candidates -> hands off with pending work saved
    real_run_search = pipeline.run_search

    def first(job):
        job.deadline = time.monotonic()  # out of time immediately
        return real_run_search(job)

    monkeypatch.setattr(pipeline, "run_search", first)
    assert jobs.run(sid) == "continue"
    with session_scope() as s:
        row = s.get(Search, sid)
        assert row.status == "queued" and len(row.pending) == 5 and row.new_leads == 0
    monkeypatch.setattr(pipeline, "run_search", real_run_search)
    assert jobs.run(sid) == "done"
    s = client.json("GET", f"/api/searches/{sid}").json
    assert s["status"] == "done" and s["new_leads"] == 5
    assert mock_google["calls"] == 1  # the second run did not search Google again


def test_claim_prevents_double_processing(client, mock_google):
    client.signup("a@example.com")
    sid = _create(client)
    with session_scope() as s:
        assert jobs._claim(s, sid) is True
        assert jobs._claim(s, sid) is False  # already running with a fresh heartbeat
    assert jobs.run(sid) == "skipped"


def test_cancel_stops_the_run(client, mock_google):
    client.signup("a@example.com")
    sid = _create(client)
    client.json("POST", "/api/searches/cancel", {"id": sid})
    assert jobs.run(sid) == "stopped"
    assert client.json("GET", f"/api/searches/{sid}").json["status"] == "stopped"


def test_duplicate_phones_and_do_not_contact_are_skipped(client, mock_google):
    client.signup("a@example.com")
    sid = _create(client)
    jobs.run(sid)
    leads = client.json("GET", "/api/leads").json["leads"]
    client.json("POST", f"/api/leads/{leads[0]['id']}/mark", {"action": "no"})
    client.json("DELETE", f"/api/leads/{leads[0]['id']}")
    # Same businesses come back under new place ids: phone dedupe and DNC must catch them
    mock_google["results"] = [dict(p, id="new-" + p["id"]) for p in fake_places(3)]
    sid2 = client.json("POST", "/api/searches", {"category": "gyms near me", "areas": "Bhiwani", "wanted": 3}).json["id"]
    jobs.run(sid2)
    s = client.json("GET", f"/api/searches/{sid2}").json
    assert s["new_leads"] == 0 and s["skipped"] >= 1 and s["duplicates"] >= 2


def test_mark_sent_counts_today_and_undo(client, mock_google):
    client.signup("a@example.com")
    jobs.run(_create(client))
    lead = client.json("GET", "/api/leads").json["leads"][0]
    assert lead["wa_link"].startswith("https://wa.me/91")
    client.json("POST", f"/api/leads/{lead['id']}/mark", {"action": "sent"})
    st = client.json("GET", "/api/status").json
    assert st["sent_today"] == 1 and st["totals"]["contacted"] == 1
    client.json("POST", f"/api/leads/{lead['id']}/mark", {"action": "new"})
    assert client.json("GET", "/api/status").json["sent_today"] == 0


def test_template_fallback_when_ai_unavailable(client, mock_google):
    client.signup("a@example.com", name="Riya Sharma")
    jobs.run(_create(client))
    lead = client.json("GET", "/api/leads").json["leads"][0]
    assert lead["message_source"] == "template" and "Riya" in lead["message"]


def test_context_merges_platform_ai_settings(client):
    client.signup("a@example.com")
    ws = db.query(Workspace).one()
    ctx = wsmod.context(db, ws)
    assert ctx.settings["_scope"] == ws.id and ctx.plan.id == "free"
    assert ctx.settings["language"] == "English"


def test_welcome_answers_are_saved_and_used_in_messages(client):
    from engine import drafter
    client.signup("a@example.com", name="Riya Sharma")
    r = client.json("POST", "/api/settings", {"my_services": "Websites for clinics",
                                              "message_notes": "Ready in 5 days, from Rs 4,999",
                                              "portfolio_link": "riya.design"})
    s = r.json["settings"]
    assert s["message_notes"] == "Ready in 5 days, from Rs 4,999" and s["portfolio_link"] == "https://riya.design"
    ws = db.query(Workspace).one()
    ctx = wsmod.context(db, ws)
    prompt = drafter.build_prompt({"name": "Smile Dental", "site_type": "none", "issues": []}, ctx.settings)
    assert "Websites for clinics" in prompt and "Ready in 5 days, from Rs 4,999" in prompt
    text, source, _ = drafter.draft_message({"name": "Smile Dental", "site_type": "none", "issues": []}, ctx.settings)
    assert "https://riya.design" in text and "Ready in 5 days" in text  # template fallback includes both
