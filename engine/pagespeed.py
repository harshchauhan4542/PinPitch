"""Optional Google PageSpeed Insights mobile score (free; uses your Google key if the
PageSpeed Insights API is enabled in the same Cloud project)."""
import requests

from . import db

URL = "https://www.googleapis.com/pagespeedonline/v5/runPagespeed"


def mobile_score(url, api_key=""):
    params = {"url": url, "strategy": "mobile", "category": "performance"}
    if api_key:
        params["key"] = api_key
    try:
        resp = requests.get(URL, params=params, timeout=90)
        db.bump_usage("pagespeed")
        if resp.status_code != 200:
            return None
        score = resp.json()["lighthouseResult"]["categories"]["performance"]["score"]
        return round(score * 100) if score is not None else None
    except (requests.RequestException, KeyError, ValueError, TypeError):
        return None
