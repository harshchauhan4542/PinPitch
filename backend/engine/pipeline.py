"""Find, then audit, then draft, for one workspace.

The caller supplies a context (see web/jobs.py) with:
    ctx.settings      workspace profile merged with platform AI settings (see drafter.py)
    ctx.places_key    ctx.pagespeed_key
    ctx.plan          the workspace's plan (limits)
    ctx.store         Places cache and call caps for this workspace
    ctx.repo          workspace-scoped data access (leads, searches, credits)

A run is resumable: candidates found on Google are saved on the search as `pending`, and each
processed one is removed. If the time budget runs out, the search goes back to "queued" and the
next run continues where this one stopped.
"""
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from . import audit, drafter, pagespeed, phone, places, scoring

AUDIT_PARALLEL = 4


class Job:
    def __init__(self, ctx, search_id, cancelled=None, deadline=None, printer=None):
        self.ctx = ctx
        self.search_id = search_id
        self.cancelled = cancelled or (lambda: False)
        self.deadline = deadline
        self.printer = printer
        self.log = list(ctx.repo.get_search(search_id).get("log") or [])

    def say(self, msg):
        self.log.append({"t": datetime.now(timezone.utc).isoformat(timespec="seconds"), "msg": msg})
        self.log = self.log[-80:]
        if self.printer:
            self.printer(msg)
        self.ctx.repo.update_search(self.search_id, log=self.log)

    def out_of_time(self):
        return self.deadline is not None and time.monotonic() >= self.deadline


def build_queries(category, areas, center=None, radius_km=None, wanted=20, bbox=None):
    """Each query is {"text", "rect", "label"}. With a map spot, results are restricted to a box
    around it, and big areas are split into tiles so they can return more than 60 places."""
    category = category.strip()
    if center and radius_km:
        box = places.rect_around(center[0], center[1], radius_km)
        n = 1
        if radius_km >= 1.5 and wanted > 40:
            n = 2
        if radius_km >= 4 and wanted > 120:
            n = 3
        tiles = places.split_rect(box, n)
        return [{"text": category, "rect": t, "label": f"{category}, area {i + 1} of {len(tiles)}" if n > 1 else category}
                for i, t in enumerate(tiles)]
    areas = [a.strip() for a in areas if a and a.strip()]
    if bbox and areas:
        # Whole city: split its boundary into parts so a big city returns more than 60 places.
        n = 2 if wanted <= 120 else 3
        tiles = places.split_rect(bbox, n)
        return [{"text": category, "rect": t, "label": f"{category} in {areas[0]}, part {i + 1} of {len(tiles)}"}
                for i, t in enumerate(tiles)]
    if not areas:
        return [{"text": category, "rect": None, "label": category}]
    # Google is picky about wording: "gyms in Bhiwani, Haryana" can return 3 places while
    # "gym in Bhiwani" returns 20. The second wording is only searched if the first comes up short.
    texts = []
    for a in areas:
        texts.append(f"{category} in {a}")
    for a in areas:
        texts.append(f"{singular(category)} in {a.split(',')[0].strip()}")
    seen, out = set(), []
    for t in texts:
        if t.lower() not in seen:
            seen.add(t.lower())
            out.append({"text": t, "rect": None, "label": t})
    return out


def singular(phrase):
    words = phrase.strip().split()
    if not words:
        return phrase
    w = words[-1]
    lw = w.lower()
    if lw.endswith("ies") and len(w) > 4:
        w = w[:-3] + "y"
    elif lw.endswith(("sses", "ches", "shes", "xes")):
        w = w[:-2]
    elif lw.endswith("s") and not lw.endswith("ss") and len(w) > 3:
        w = w[:-1]
    return " ".join(words[:-1] + [w])


def _find_candidates(job, search):
    ctx, s, repo = job.ctx, job.ctx.settings, job.ctx.repo
    region = s.get("region_code", "IN")
    cc = s.get("country_code", "91")
    wanted = search["wanted"]
    budget = ctx.plan.places_calls_per_search
    center = (search["center_lat"], search["center_lng"]) if search.get("center_lat") is not None else None
    radius = search.get("radius_km") or None
    pincode = (search.get("pincode") or "").strip()
    bbox = None
    if not center and len(search["areas"]) == 1 and wanted > 50:
        bbox = places.area_viewport(ctx.store, search["areas"][0], ctx.places_key, region)
    queries = build_queries(search["category"], search["areas"], center, radius, wanted, bbox)
    if bbox:
        job.say(f"Covering all of {search['areas'][0]} in {len(queries)} parts to get past Google's 60-per-search limit.")

    stats = {"found": 0, "duplicates": 0, "skipped": 0, "outside": 0, "has_website": 0,
             "calls": search.get("places_calls") or 0}
    candidates, seen_ids, seen_phones = [], set(), set()
    pages = [0] * len(queries)
    done = [False] * len(queries)

    def on_call():
        stats["calls"] += 1
        repo.update_search(job.search_id, places_calls=stats["calls"])

    while len(candidates) < wanted and not all(done) and not job.cancelled():
        for qi, q in enumerate(queries):
            if done[qi] or len(candidates) >= wanted or job.cancelled():
                continue
            want = pages[qi] + 1
            if want > places.MAX_PAGES:
                done[qi] = True
                continue
            cached, _ = places.cached_pages(ctx.store, q["text"], region, q["rect"])
            if want > cached and stats["calls"] >= budget:
                job.say(f"Used this search's allowance of {budget} Google lookups.")
                done = [True] * len(queries)
                break
            source = "saved results" if want <= cached else "Google Maps"
            job.say(f"Searching \"{q['label']}\", page {want} ({source})")
            results, _, exhausted = places.search(
                ctx.store, q["text"], ctx.places_key, pages=want, region_code=region, on_call=on_call, rect=q["rect"],
            )
            pages[qi] = want
            if exhausted:
                done[qi] = True
            for raw in results:
                p = places.simplify(raw)
                if not p["place_id"] or p["place_id"] in seen_ids:
                    continue
                seen_ids.add(p["place_id"])
                stats["found"] += 1
                if center and p.get("lat") is not None:
                    p["distance_km"] = round(places.distance_km(center[0], center[1], p["lat"], p["lng"]), 2)
                    if p["distance_km"] > radius:
                        stats["outside"] += 1
                        continue
                if pincode and pincode not in (p.get("address") or ""):
                    stats["outside"] += 1
                    continue
                if p["status"] != "OPERATIONAL":
                    stats["skipped"] += 1
                    continue
                if audit.has_own_website(p["website"]):
                    stats["has_website"] += 1  # only businesses without a website of their own are leads
                    continue
                digits = phone.normalise(p["international_phone"], p["national_phone"], cc)
                if not digits:
                    stats["skipped"] += 1
                    continue
                if digits in seen_phones or repo.lead_exists(p["place_id"]) or repo.phone_known(digits):
                    stats["duplicates"] += 1
                    continue
                if repo.is_dnc(digits):
                    stats["skipped"] += 1
                    continue
                seen_phones.add(digits)
                p["phone_digits"] = digits
                candidates.append(p)
                if len(candidates) >= wanted:
                    break
        repo.update_search(job.search_id, found=stats["found"], duplicates=stats["duplicates"],
                           skipped=stats["skipped"], outside=stats["outside"])
    return candidates, stats


def check_site(ctx, p):
    """Audit one business's website (network only, safe to run in a thread)."""
    result = audit.audit(p.get("website"))
    speed = None
    if ctx.plan.pagespeed and result["site_type"] in ("weak", "ok") and result["final_url"]:
        speed = pagespeed.mobile_score(result["final_url"], ctx.pagespeed_key)
    return result, speed


def build_lead(ctx, p, result, speed, search_id=None, log=None):
    """Score the audited business and draft its message. Returns the lead dict (not saved)."""
    s = ctx.settings
    cc = s.get("country_code", "91")
    issues = list(result["issues"])
    if speed is not None and speed < 50:
        issues.append(f"slow on mobile (Google speed score {speed}/100)")
    site_type = result["site_type"]
    if site_type in ("weak", "ok"):
        site_type = "weak" if len(issues) >= 2 else "ok"

    mobile = phone.likely_mobile(p["phone_digits"], cc)
    lead = {
        "place_id": p["place_id"],
        "name": p["name"],
        "phone": p.get("international_phone") or p.get("national_phone") or "",
        "phone_digits": p["phone_digits"],
        "likely_mobile": None if mobile is None else int(mobile),
        "address": p.get("address", ""),
        "category": p.get("category", ""),
        "maps_url": p.get("maps_url", ""),
        "website": p.get("website", ""),
        "rating": p.get("rating"),
        "reviews": p.get("reviews") or 0,
        "site_type": site_type,
        "issues": issues,
        "tech_notes": result["tech_notes"] + (["Check the site by hand before mentioning it"] if result["needs_check"] else []),
        "platform": result["platform"],
        "speed_score": speed,
        "search_id": search_id,
        "lat": p.get("lat"),
        "lng": p.get("lng"),
        "distance_km": p.get("distance_km"),
    }
    lead["priority"] = scoring.priority(site_type, lead["reviews"], lead["rating"], mobile, len(issues))

    if s.get("skip_ok_sites") and site_type == "ok":
        lead["status"] = "skipped"
        lead["message"] = ""
    else:
        text, source, err = drafter.draft_message(lead, s)
        lead["message"], lead["message_source"] = text, source
        if err and log:
            log(f"Used a template for {p['name']}: {err}")
    return lead


def run_search(job):
    """Returns "done", "stopped", "failed" or "continue" (time budget used up; run again to resume)."""
    ctx, repo = job.ctx, job.ctx.repo
    search = repo.get_search(job.search_id)
    try:
        if search.get("pending") is None:
            repo.update_search(job.search_id, stage="Searching Google Maps")
            try:
                candidates, stats = _find_candidates(job, search)
            except places.PlacesError as e:
                job.say(str(e))
                repo.update_search(job.search_id, status="failed", stage="Google search failed", error=str(e),
                                   finished_at=_now())
                return "failed"
            job.say(
                f"Found {stats['found']} places: {len(candidates)} new without a website, "
                f"{stats['has_website']} left out because they already have one, "
                f"{stats['duplicates']} already in your list, "
                f"{stats['skipped']} skipped (no phone, closed, or on your do-not-contact list)"
                + (f", {stats['outside']} outside your area." if stats["outside"] else ".")
            )
            repo.update_search(job.search_id, stage="Checking websites and writing messages",
                               total=len(candidates), done=0, pending=candidates)
            saved, processed = 0, 0
        else:
            candidates = search["pending"]
            saved, processed = search.get("new_leads") or 0, search.get("done") or 0
            job.say(f"Continuing: {len(candidates)} businesses left to check.")
            repo.update_search(job.search_id, stage="Checking websites and writing messages")

        total = processed + len(candidates)
        remaining = list(candidates)
        with ThreadPoolExecutor(max_workers=AUDIT_PARALLEL) as pool:
            while remaining:
                if job.cancelled():
                    break
                if job.out_of_time():
                    repo.update_search(job.search_id, status="queued", stage="Continuing in a moment", pending=remaining)
                    return "continue"
                credits = repo.leads_remaining()
                if credits <= 0:
                    job.say("You've used all new leads on your plan for this month. Upgrade to keep going.")
                    repo.update_search(job.search_id, status="done", pending=[], finished_at=_now(),
                                       stage=f"Stopped at your plan's monthly limit. {saved} new leads ready.")
                    return "done"
                batch = remaining[:min(AUDIT_PARALLEL, credits)]
                checks = list(pool.map(lambda p: check_site(ctx, p), batch))
                for p, (result, speed) in zip(batch, checks):
                    processed += 1
                    job.say(f"{processed}/{total}  {p['name']}: checking {'website' if p.get('website') else 'listing'}")
                    try:
                        lead = build_lead(ctx, p, result, speed, job.search_id, job.say)
                        if repo.insert_lead(lead):
                            saved += 1
                            job.say(f"{processed}/{total}  {p['name']}: {lead['site_type']}, priority {lead['priority']}")
                    except Exception as e:  # one bad site must not stop the run
                        job.say(f"{processed}/{total}  {p['name']}: failed ({e})")
                remaining = remaining[len(batch):]
                repo.update_search(job.search_id, done=processed, new_leads=saved, pending=remaining)

        if job.cancelled():
            repo.update_search(job.search_id, status="stopped", stage=f"Stopped. {saved} leads saved.",
                               pending=[], finished_at=_now())
            job.say("Stopped by you.")
            return "stopped"
        repo.update_search(job.search_id, status="done", stage=f"Done. {saved} new leads ready.",
                           pending=[], finished_at=_now())
        job.say(f"Done. {saved} new leads ready.")
        return "done"
    except Exception as e:
        job.say(f"Unexpected error: {e}")
        repo.update_search(job.search_id, status="failed", stage="Failed", error=str(e)[:500], finished_at=_now())
        return "failed"


def redraft(ctx, lead):
    text, source, err = drafter.draft_message(lead, ctx.settings)
    return text, source, err


def reaudit(ctx, lead):
    result = audit.audit(lead.get("website"))
    priority = scoring.priority(result["site_type"], lead["reviews"], lead["rating"],
                                None if lead["likely_mobile"] is None else bool(lead["likely_mobile"]),
                                len(result["issues"]))
    return {"site_type": result["site_type"], "issues": result["issues"], "tech_notes": result["tech_notes"],
            "platform": result["platform"], "priority": priority}


def _now():
    return datetime.now(timezone.utc)
