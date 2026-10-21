"""Find, then audit, then draft. Runs one search at a time in a background thread."""
import threading
from datetime import datetime

from . import audit, db, drafter, pagespeed, phone, places, scoring
from . import settings as cfg


class BusyError(Exception):
    pass


class Job:
    def __init__(self, search_id, printer=None):
        self.search_id = search_id
        self.cancel = threading.Event()
        self.log = []
        self.printer = printer

    def say(self, msg):
        line = {"t": datetime.now().strftime("%H:%M:%S"), "msg": msg}
        self.log.append(line)
        if self.printer:
            self.printer(msg)
        db.update_search(self.search_id, log=self.log)


_active = {"job": None}
_active_lock = threading.Lock()


def active_job():
    return _active["job"]


def start_search(category, areas, wanted, center=None, radius_km=None, pincode="", place_label=""):
    with _active_lock:
        if _active["job"] is not None:
            raise BusyError("A search is already running. Wait for it to finish or stop it.")
        search_id = db.create_search(category, areas, wanted, center, radius_km, pincode, place_label)
        job = Job(search_id)
        _active["job"] = job

    def runner():
        try:
            run_search(job)
        finally:
            with _active_lock:
                _active["job"] = None

    threading.Thread(target=runner, daemon=True).start()
    return search_id


def cancel_active():
    job = _active["job"]
    if job:
        job.cancel.set()
        return True
    return False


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


def _find_candidates(job, s, search):
    key = cfg.get_key("GOOGLE_PLACES_KEY")
    region = s.get("region_code", "IN")
    cc = s.get("country_code", "91")
    wanted = search["wanted"]
    budget = int(s.get("max_places_calls_per_search", 9))
    center = (search["center_lat"], search["center_lng"]) if search.get("center_lat") is not None else None
    radius = search.get("radius_km") or None
    pincode = (search.get("pincode") or "").strip()
    bbox = None
    if not center and len(search["areas"]) == 1 and wanted > 50:
        bbox = places.area_viewport(search["areas"][0], key, region, int(s.get("monthly_places_cap", 900)))
    queries = build_queries(search["category"], search["areas"], center, radius, wanted, bbox)
    if bbox:
        job.say(f"Covering all of {search['areas'][0]} in {len(queries)} parts to get past Google's 60-per-search limit.")

    stats = {"found": 0, "duplicates": 0, "skipped": 0, "outside": 0, "calls": 0}
    candidates, seen_ids, seen_phones = [], set(), set()
    pages = [0] * len(queries)
    done = [False] * len(queries)

    def on_call():
        stats["calls"] += 1
        db.update_search(job.search_id, places_calls=stats["calls"])

    while len(candidates) < wanted and not all(done) and not job.cancel.is_set():
        for qi, q in enumerate(queries):
            if done[qi] or len(candidates) >= wanted or job.cancel.is_set():
                continue
            want = pages[qi] + 1
            if want > places.MAX_PAGES:
                done[qi] = True
                continue
            cached, _ = places.cached_pages(q["text"], region, q["rect"])
            if want > cached and stats["calls"] >= budget:
                job.say(f"Reached the limit of {budget} Google calls for one search (change it in Settings).")
                done = [True] * len(queries)
                break
            source = "saved results" if want <= cached else "Google Maps"
            job.say(f"Searching \"{q['label']}\", page {want} ({source})")
            results, _, exhausted = places.search(
                q["text"], key, pages=want, region_code=region,
                monthly_cap=int(s.get("monthly_places_cap", 900)), on_call=on_call, rect=q["rect"],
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
                digits = phone.normalise(p["international_phone"], p["national_phone"], cc)
                if not digits:
                    stats["skipped"] += 1
                    continue
                if digits in seen_phones or db.lead_exists(p["place_id"]) or db.phone_known(digits):
                    stats["duplicates"] += 1
                    continue
                if db.is_dnc(digits):
                    stats["skipped"] += 1
                    continue
                seen_phones.add(digits)
                p["phone_digits"] = digits
                candidates.append(p)
                if len(candidates) >= wanted:
                    break
        db.update_search(
            job.search_id, found=stats["found"], duplicates=stats["duplicates"], skipped=stats["skipped"],
            outside=stats["outside"],
        )
    return candidates, stats


def process_candidate(p, s, search_id=None, log=None):
    """Audit one business, score it, draft its message and save it. Returns the lead id."""
    cc = s.get("country_code", "91")
    result = audit.audit(p.get("website"))
    issues = list(result["issues"])
    speed = None
    if s.get("use_pagespeed") and result["site_type"] in ("weak", "ok") and result["final_url"]:
        speed = pagespeed.mobile_score(result["final_url"], cfg.get_key("GOOGLE_PLACES_KEY"))
        if speed is not None and speed < 50:
            issues.append(f"slow on mobile (Google speed score {speed}/100)")
    site_type = result["site_type"]
    if site_type in ("weak", "ok"):
        site_type = "weak" if len(issues) >= 2 else "ok"

    mobile = phone.likely_mobile(p["phone_digits"], cc)
    lead = {
        "place_id": p["place_id"],
        "name": p["name"],
        "phone": p.get("international_phone") or p.get("national_phone"),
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
    return db.insert_lead(lead), lead


def run_search(job):
    s = cfg.load()
    search = db.get_search(job.search_id)
    db.update_search(job.search_id, status="running", stage="Searching Google Maps")
    try:
        try:
            candidates, stats = _find_candidates(job, s, search)
        except places.PlacesError as e:
            job.say(str(e))
            db.update_search(job.search_id, status="failed", stage="Google search failed", error=str(e),
                             finished_at=db.now())
            return

        job.say(
            f"Found {stats['found']} places: {len(candidates)} new, {stats['duplicates']} already in your list, "
            f"{stats['skipped']} skipped (no phone, closed, or on your do-not-contact list)"
            + (f", {stats['outside']} outside your area." if stats["outside"] else ".")
        )
        db.update_search(job.search_id, stage="Checking websites and writing messages",
                         total=len(candidates), done=0)

        saved = 0
        for i, p in enumerate(candidates, start=1):
            if job.cancel.is_set():
                break
            job.say(f"{i}/{len(candidates)}  {p['name']}: checking {'website' if p.get('website') else 'listing'}")
            try:
                lead_id, lead = process_candidate(p, s, job.search_id, job.say)
                if lead_id:
                    saved += 1
                    job.say(f"{i}/{len(candidates)}  {p['name']}: {lead['site_type']}, priority {lead['priority']}")
            except Exception as e:  # one bad site must not stop the run
                job.say(f"{i}/{len(candidates)}  {p['name']}: failed ({e})")
            db.update_search(job.search_id, done=i, new_leads=saved)

        if job.cancel.is_set():
            db.update_search(job.search_id, status="stopped", stage=f"Stopped. {saved} leads saved.",
                             finished_at=db.now())
            job.say("Stopped by you.")
        else:
            db.update_search(job.search_id, status="done", stage=f"Done. {saved} new leads ready.",
                             finished_at=db.now())
            job.say(f"Done. {saved} new leads ready.")
    except Exception as e:
        job.say(f"Unexpected error: {e}")
        db.update_search(job.search_id, status="failed", stage="Failed", error=str(e), finished_at=db.now())


def redraft(lead_id):
    s = cfg.load()
    lead = db.get_lead(lead_id)
    text, source, err = drafter.draft_message(lead, s)
    return db.update_lead(lead_id, message=text, message_source=source), err


def reaudit(lead_id):
    lead = db.get_lead(lead_id)
    result = audit.audit(lead.get("website"))
    priority = scoring.priority(result["site_type"], lead["reviews"], lead["rating"],
                                None if lead["likely_mobile"] is None else bool(lead["likely_mobile"]),
                                len(result["issues"]))
    return db.update_lead(lead_id, site_type=result["site_type"], issues=result["issues"],
                          tech_notes=result["tech_notes"], platform=result["platform"], priority=priority)
