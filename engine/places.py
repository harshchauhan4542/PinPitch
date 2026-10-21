"""Google Places API (New) Text Search with caching and hard call limits.

One request returns up to 20 places and a search can page up to 60. Asking for phone,
website and rating puts each request in the Enterprise tier (1,000 free calls a month),
so we count every call and stop well before the free allowance runs out.
"""
import hashlib
import json
import math
import time
from datetime import datetime

import requests

from . import db
from .settings import CACHE_DIR

URL = "https://places.googleapis.com/v1/places:searchText"
FIELDS = ",".join([
    "places.id",
    "places.displayName",
    "places.formattedAddress",
    "places.nationalPhoneNumber",
    "places.internationalPhoneNumber",
    "places.websiteUri",
    "places.rating",
    "places.userRatingCount",
    "places.businessStatus",
    "places.googleMapsUri",
    "places.primaryTypeDisplayName",
    "places.location",
    "nextPageToken",
])
CACHE_MAX_AGE_DAYS = 30
MAX_PAGES = 3  # Google stops at 60 results per query


class PlacesError(Exception):
    pass


class PlacesLimitError(PlacesError):
    pass


def _rect_key(rect):
    if not rect:
        return ""
    return "|" + ",".join(f"{v:.4f}" for v in (rect["south"], rect["west"], rect["north"], rect["east"]))


def _cache_path(query, region, rect=None):
    h = hashlib.sha1(f"{region}|{query.strip().lower()}{_rect_key(rect)}".encode()).hexdigest()[:16]
    p = CACHE_DIR / "places"
    p.mkdir(exist_ok=True)
    return p / f"{h}.json"


def _load_cache(path):
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    age = (datetime.now() - datetime.fromisoformat(data["fetched_at"])).days
    return data if age <= CACHE_MAX_AGE_DAYS else None


def _request(api_key, body, monthly_cap):
    month = datetime.now().strftime("%Y-%m")
    if db.usage("places", month) >= monthly_cap:
        raise PlacesLimitError(
            f"Monthly Places limit reached ({monthly_cap} calls). It resets on the 1st. "
            "You can raise it in Settings, but above 1,000 calls Google starts charging."
        )
    headers = {"X-Goog-Api-Key": api_key, "X-Goog-FieldMask": FIELDS, "Content-Type": "application/json"}
    try:
        resp = requests.post(URL, json=body, headers=headers, timeout=30)
    except requests.RequestException as e:
        raise PlacesError(f"Could not reach Google Places: {e}") from e
    db.bump_usage("places")
    if resp.status_code != 200:
        try:
            msg = resp.json().get("error", {}).get("message", resp.text[:300])
        except ValueError:
            msg = resp.text[:300]
        hint = ""
        if resp.status_code == 403:
            hint = " Check that Places API (New) is enabled, billing is on, and the key is allowed to use Places API."
        elif resp.status_code == 400 and "API key" in msg:
            hint = " The Google Places key looks wrong. Paste it again in Settings."
        raise PlacesError(f"Google Places returned {resp.status_code}: {msg}{hint}")
    return resp.json()


def cached_pages(query, region_code="IN", rect=None):
    """How many pages of this query are already saved, so the caller can budget calls."""
    cache = _load_cache(_cache_path(query, region_code, rect))
    if not cache:
        return 0, False
    return len(cache["pages"]), cache["exhausted"]


def search(query, api_key, pages=1, region_code="IN", monthly_cap=900, on_call=None, rect=None):
    """Return (places, calls_made, exhausted). Reuses cached pages; only new pages cost calls.
    rect = {"south","west","north","east"} limits results strictly to that box."""
    if not api_key:
        raise PlacesError("Add your Google Places key in Settings first.")
    pages = max(1, min(pages, MAX_PAGES))
    path = _cache_path(query, region_code, rect)
    cache = _load_cache(path) or {"query": query, "pages": [], "next": None, "exhausted": False}
    calls = 0

    while len(cache["pages"]) < pages and not cache["exhausted"]:
        body = {"textQuery": query, "pageSize": 20, "regionCode": region_code, "languageCode": "en"}
        if rect:
            body["locationRestriction"] = {"rectangle": {
                "low": {"latitude": rect["south"], "longitude": rect["west"]},
                "high": {"latitude": rect["north"], "longitude": rect["east"]},
            }}
        if cache["pages"]:
            body["pageToken"] = cache["next"]
        try:
            data = _request(api_key, body, monthly_cap)
        except PlacesError as e:
            if cache["pages"] and "400" in str(e):
                # Page token expired since it was cached: start this query again from page 1.
                cache = {"query": query, "pages": [], "next": None, "exhausted": False}
                calls += 1
                continue
            raise
        calls += 1
        if on_call:
            on_call()
        cache["pages"].append(data.get("places", []))
        cache["next"] = data.get("nextPageToken")
        cache["exhausted"] = not cache["next"]
        cache["fetched_at"] = datetime.now().isoformat(timespec="seconds")
        path.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
        if not cache["exhausted"]:
            time.sleep(1.5)  # page tokens need a moment before they work

    places = [p for page in cache["pages"][:pages] for p in page]
    exhausted = cache["exhausted"] and len(cache["pages"]) <= pages
    return places, calls, exhausted


def simplify(place):
    return {
        "place_id": place.get("id"),
        "name": (place.get("displayName") or {}).get("text", "Unnamed"),
        "address": place.get("formattedAddress", ""),
        "national_phone": place.get("nationalPhoneNumber", ""),
        "international_phone": place.get("internationalPhoneNumber", ""),
        "website": place.get("websiteUri", ""),
        "rating": place.get("rating"),
        "reviews": place.get("userRatingCount") or 0,
        "status": place.get("businessStatus", "OPERATIONAL"),
        "maps_url": place.get("googleMapsUri", ""),
        "category": (place.get("primaryTypeDisplayName") or {}).get("text", ""),
        "lat": (place.get("location") or {}).get("latitude"),
        "lng": (place.get("location") or {}).get("longitude"),
    }


# ---------- geometry for precise-area searches ----------

def distance_km(lat1, lng1, lat2, lng2):
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def rect_around(lat, lng, radius_km):
    dlat = radius_km / 111.32
    dlng = radius_km / (111.32 * max(0.01, math.cos(math.radians(lat))))
    return {"south": lat - dlat, "west": lng - dlng, "north": lat + dlat, "east": lng + dlng}


def split_rect(rect, n):
    """Split a box into n x n tiles. Each tile is its own search, so a big area can
    return more than Google's 60-results-per-search limit."""
    if n <= 1:
        return [rect]
    h = (rect["north"] - rect["south"]) / n
    w = (rect["east"] - rect["west"]) / n
    tiles = []
    for i in range(n):
        for j in range(n):
            tiles.append({"south": rect["south"] + i * h, "north": rect["south"] + (i + 1) * h,
                          "west": rect["west"] + j * w, "east": rect["west"] + (j + 1) * w})
    # Search the middle tiles first: they're closest to the chosen spot.
    mid_lat = (rect["north"] + rect["south"]) / 2
    mid_lng = (rect["east"] + rect["west"]) / 2
    tiles.sort(key=lambda t: distance_km(mid_lat, mid_lng, (t["north"] + t["south"]) / 2, (t["east"] + t["west"]) / 2))
    return tiles


# ---------- whole-city searches ----------

AREA_TYPES = {"locality", "administrative_area_level_2", "administrative_area_level_3", "sublocality",
              "sublocality_level_1", "postal_town", "colloquial_area", "neighborhood"}


def area_viewport(text, api_key, region_code="IN", monthly_cap=900):
    """Google's boundary box for a city or area name ("Kolkata"), or None if it isn't an area.
    Uses one cheap lookup (viewport only), cached so repeat searches are free."""
    path = _cache_path("viewport:" + text, region_code)
    cache = _load_cache(path)
    if cache is None:
        month = datetime.now().strftime("%Y-%m")
        if db.usage("places", month) >= monthly_cap:
            raise PlacesLimitError(f"Monthly Places limit reached ({monthly_cap} calls).")
        headers = {"X-Goog-Api-Key": api_key, "X-Goog-FieldMask": "places.viewport,places.types,places.displayName",
                   "Content-Type": "application/json"}
        try:
            resp = requests.post(URL, json={"textQuery": text, "pageSize": 1, "regionCode": region_code},
                                 headers=headers, timeout=20)
        except requests.RequestException:
            return None
        db.bump_usage("places")
        if resp.status_code != 200:
            return None
        found = (resp.json().get("places") or [None])[0]
        cache = {"place": found, "fetched_at": datetime.now().isoformat(timespec="seconds")}
        path.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
    place = cache.get("place")
    if not place or not AREA_TYPES & set(place.get("types", [])) or not place.get("viewport"):
        return None
    lo, hi = place["viewport"]["low"], place["viewport"]["high"]
    rect = {"south": lo["latitude"], "west": lo["longitude"], "north": hi["latitude"], "east": hi["longitude"]}
    size = max(distance_km(rect["south"], rect["west"], rect["north"], rect["west"]),
               distance_km(rect["south"], rect["west"], rect["south"], rect["east"]))
    return rect if 1 <= size <= 80 else None
