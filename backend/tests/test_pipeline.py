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


def test_portfolio_link_change_updates_unsent_messages_only(client, mock_google):
    client.signup("a@example.com")
    jobs.run(_create(client))
    leads = client.json("GET", "/api/leads").json["leads"]
    sent = leads[0]
    client.json("POST", f"/api/leads/{sent['id']}/mark", {"action": "sent"})

    def messages():
        return {l["id"]: l["message"] for l in client.json("GET", "/api/leads").json["leads"]}

    r = client.json("POST", "/api/settings", {"portfolio_link": "riya.design"})
    assert r.json["messages_updated"] == len(leads) - 1
    m = messages()
    assert "https://riya.design" not in m[sent["id"]]
    assert all(m[l["id"]].endswith("https://riya.design") for l in leads[1:])

    client.json("POST", "/api/settings", {"portfolio_link": "new.design"})
    m = messages()
    assert all("riya.design" not in m[l["id"]] and m[l["id"]].count("https://new.design") == 1 for l in leads[1:])

    assert client.json("POST", "/api/settings", {"language": "English"}).json["messages_updated"] == 0
    client.json("POST", "/api/settings", {"portfolio_link": ""})
    assert all("new.design" not in text for text in messages().values())


def test_full_name_and_work_answers_reach_the_message(client):
    from engine import drafter
    client.signup("a@example.com", name="Harsh Vardhan")
    lead = {"name": "Mehta Dental", "site_type": "none", "issues": []}
    ws = db.query(Workspace).one()
    prompt = drafter.build_prompt(lead, wsmod.context(db, ws).settings)
    assert "Harsh Vardhan" in prompt and "sender's work" not in prompt  # unanswered questions add nothing

    s = client.json("POST", "/api/settings", {"past_work": "2 dental clinics in Rohtak", "price_from": "Rs 4,999",
                                              "delivery_time": "5 days", "proof": ""}).json["settings"]
    assert s["past_work"] == "2 dental clinics in Rohtak"
    ws = db.query(Workspace).one()
    settings = wsmod.context(db, ws).settings
    prompt = drafter.build_prompt(lead, settings)
    assert "Websites already made for: 2 dental clinics in Rohtak" in prompt and "Prices start from: Rs 4,999" in prompt
    assert "real result" not in prompt
    text = drafter.template_message(lead, settings)
    assert "I'm Harsh Vardhan" in text and "I've made websites for 2 dental clinics in Rohtak." in text
    assert "Websites start from Rs 4,999, ready in 5 days." in text


def test_message_shapes_vary_and_fit_the_business():
    from engine import drafter
    settings = {"my_name": "Riya", "my_services": "websites", "_scope": "shape-test"}
    no_site = {"name": "Smile Dental", "site_type": "none", "issues": []}
    shapes = []
    for _ in range(30):
        prompt, shape = drafter._build(no_site, settings)
        assert shape not in ("heads_up", "proof", "local", "reviews")  # nothing in the facts supports them
        assert shape not in shapes[-3:]  # never repeats one of the last three
        drafter._remember(f"message {len(shapes)}", shape, "shape-test")
        shapes.append(shape)
    assert "message 29" in drafter.build_prompt(no_site, settings)  # recent messages are shown to avoid copying them
    settings["past_work"] = "2 clinics"
    assert any(drafter._build(no_site, settings)[1] == "proof" for _ in range(200))


def test_only_businesses_without_a_website_become_leads(client, mock_google):
    client.signup("a@example.com")
    mock_google["results"] = (
        fake_places(2, prefix="none")
        + fake_places(2, prefix="site", phone_start=9876600000, website="https://realgym.in")
        + fake_places(1, prefix="fb", phone_start=9876700000, website="https://www.facebook.com/somegym")
        + fake_places(1, prefix="ig", phone_start=9876800000, website="instagram.com/somegym")
    )
    sid = _create(client, wanted=10)
    assert jobs.run(sid) == "done"
    leads = client.json("GET", "/api/leads").json["leads"]
    assert sorted(lead["place_id"] for lead in leads) == ["fb0", "ig0", "none0", "none1"]
    log = " ".join(e["msg"] for e in client.json("GET", f"/api/searches/{sid}").json["log"])
    assert "2 left out because they already have one" in log


def test_has_own_website():
    from engine import audit
    assert not audit.has_own_website("")
    assert not audit.has_own_website(None)
    assert not audit.has_own_website("https://m.facebook.com/x")
    assert not audit.has_own_website("https://linktr.ee/x")
    assert not audit.has_own_website("https://shop.business.site/")
    assert audit.has_own_website("https://www.realgym.in/")
    assert audit.has_own_website("realgym.in")
