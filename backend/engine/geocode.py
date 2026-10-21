"""Free place-name lookup using OpenStreetMap data (Photon by Komoot). No key, no Google calls."""
import requests

SEARCH_URL = "https://photon.komoot.io/api/"
REVERSE_URL = "https://photon.komoot.io/reverse"
HEADERS = {"User-Agent": "OutreachEngine/1.0 (local lead finder)"}


class GeocodeError(Exception):
    pass


def _label(props):
    parts = []
    for key in ("name", "street", "district", "locality", "city", "county", "state", "postcode"):
        v = props.get(key)
        if v and v not in parts:
            parts.append(v)
    return ", ".join(parts[:5])


def _feature(f):
    lng, lat = f["geometry"]["coordinates"]
    props = f.get("properties", {})
    return {
        "label": _label(props),
        "lat": lat,
        "lng": lng,
        "postcode": props.get("postcode", ""),
        "kind": props.get("osm_value", ""),
        "extent": props.get("extent"),  # [west, north, east, south] for areas like cities
    }


def search(query, near=None, limit=6):
    params = {"q": query, "limit": limit, "lang": "en"}
    if near:
        params["lat"], params["lon"] = near
    try:
        resp = requests.get(SEARCH_URL, params=params, headers=HEADERS, timeout=10)
        resp.raise_for_status()
    except requests.RequestException as e:
        raise GeocodeError(f"Place lookup failed: {e}") from e
    return [_feature(f) for f in resp.json().get("features", [])]


def reverse(lat, lng):
    try:
        resp = requests.get(REVERSE_URL, params={"lat": lat, "lon": lng, "lang": "en"}, headers=HEADERS, timeout=10)
        resp.raise_for_status()
    except requests.RequestException as e:
        raise GeocodeError(f"Place lookup failed: {e}") from e
    feats = resp.json().get("features", [])
    if not feats:
        return {"label": f"{lat:.5f}, {lng:.5f}", "lat": lat, "lng": lng, "postcode": "", "kind": ""}
    out = _feature(feats[0])
    out["lat"], out["lng"] = lat, lng  # keep the exact spot that was clicked
    return out

