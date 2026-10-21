"""Optional Google PageSpeed Insights mobile score (free with a key that has the PageSpeed Insights API enabled)."""
import requests

URL = "https://www.googleapis.com/pagespeedonline/v5/runPagespeed"


def mobile_score(url, api_key="", on_call=None):
    params = {"url": url, "strategy": "mobile", "category": "performance"}
    if api_key:
        params["key"] = api_key
    try:
        resp = requests.get(URL, params=params, timeout=90)
        if on_call:
            on_call()
        if resp.status_code != 200:
            return None
        score = resp.json()["lighthouseResult"]["categories"]["performance"]["score"]
        return round(score * 100) if score is not None else None
    except (requests.RequestException, KeyError, ValueError, TypeError):
        return None
