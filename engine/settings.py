"""Paths, API keys (.env) and editable settings (data/settings.json)."""
import json
import os
import threading
from pathlib import Path

from dotenv import dotenv_values, set_key

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("OUTREACH_DATA_DIR") or ROOT / "data")
CACHE_DIR = DATA_DIR / "cache"
EXPORT_DIR = Path(os.environ.get("OUTREACH_EXPORT_DIR") or ROOT / "exports")
ENV_PATH = ROOT / ".env"
SETTINGS_PATH = DATA_DIR / "settings.json"
DB_PATH = DATA_DIR / "outreach.db"

KEY_NAMES = ("GOOGLE_PLACES_KEY", "GEMINI_KEY")

DEFAULTS = {
    # About you: goes into every message
    "my_name": "",
    "my_business": "",
    "my_services": "simple websites for local businesses, redesigns, speed fixes",
    "portfolio_link": "",
    "my_city": "",
    "language": "English",  # English | Hindi | Hinglish
    "offer": "a free homepage mock-up, so you can see the idea before paying anything",
    # Where you work
    "country_code": "91",
    "region_code": "IN",
    # Gemini
    "gemini_model": "gemma-4-26b-a4b-it",
    "gemini_fallback_models": ["gemini-flash-latest", "gemini-flash-lite-latest"],
    "gemini_delay_seconds": 2,
    # Google Places safety limits
    "max_places_calls_per_search": 9,
    "monthly_places_cap": 900,  # Enterprise free tier is 1,000 calls a month
    # Website checks
    "use_pagespeed": False,
    "skip_ok_sites": False,
    # Sending habits
    "daily_send_target": 15,
    "followup_after_days": 4,
    "link_style": "web",  # web = wa.me link, app = whatsapp:// (desktop app)
    "business_hours": [10, 19],
}

for d in (DATA_DIR, CACHE_DIR, EXPORT_DIR):
    d.mkdir(parents=True, exist_ok=True)

_lock = threading.Lock()


def load():
    with _lock:
        data = {}
        if SETTINGS_PATH.exists():
            try:
                data = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                data = {}
        merged = dict(DEFAULTS)
        merged.update({k: v for k, v in data.items() if k in DEFAULTS})
        return merged


def save(updates):
    current = load()
    for key, value in updates.items():
        if key not in DEFAULTS:
            continue
        default = DEFAULTS[key]
        try:
            if isinstance(default, bool):
                value = bool(value)
            elif isinstance(default, int):
                value = int(value)
            elif isinstance(default, list) and isinstance(value, str):
                value = [v.strip() for v in value.split(",") if v.strip()]
            elif isinstance(default, str):
                value = str(value).strip()
        except (TypeError, ValueError):
            continue
        current[key] = value
    with _lock:
        SETTINGS_PATH.write_text(json.dumps(current, indent=2, ensure_ascii=False), encoding="utf-8")
    return current


def get_key(name):
    """Read a key fresh from .env so keys added while the app runs work immediately."""
    if not ENV_PATH.exists():
        return ""
    return (dotenv_values(ENV_PATH).get(name) or "").strip()


def set_api_key(name, value):
    if name not in KEY_NAMES:
        raise ValueError(f"Unknown key {name}")
    ENV_PATH.touch(exist_ok=True)
    set_key(str(ENV_PATH), name, value.strip(), quote_mode="never")


def key_status():
    """Which keys are set, plus a masked hint. Never returns the key itself."""
    out = {}
    for name in KEY_NAMES:
        value = get_key(name)
        out[name] = {"set": bool(value), "hint": f"…{value[-4:]}" if len(value) > 8 else ""}
    return out
