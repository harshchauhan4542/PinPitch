"""Per-workspace message settings, and the engine context built from them."""
from dataclasses import dataclass

from . import plans
from .config import Config
from .repo import WorkspaceRepo

LANGUAGES = ("English", "Hinglish", "Hindi")

# field: (default, kind, extra) — kind is str/int/bool/choice
FIELDS = {
    "my_name": ("", "str", 80),
    "my_business": ("", "str", 120),
    "my_services": ("simple websites for local businesses, redesigns, speed fixes", "str", 300),
    "portfolio_link": ("", "url", 300),
    "my_city": ("", "str", 120),
    "language": ("English", "choice", LANGUAGES),
    "offer": ("a free homepage mock-up, so you can see the idea before paying anything", "str", 300),
    # What the user wants every outreach message to mention (their own words)
    "message_notes": ("", "str", 500),
    # Optional answers about the user's work, given to Gemini so messages are specific to them
    "experience": ("", "str", 120),
    "past_work": ("", "str", 300),
    "price_from": ("", "str", 80),
    "delivery_time": ("", "str", 80),
    "included": ("", "str", 300),
    "difference": ("", "str", 300),
    "proof": ("", "str", 300),
    "country_code": ("91", "digits", 4),
    "region_code": ("IN", "region", 2),
    "skip_ok_sites": (False, "bool", None),
    "daily_send_target": (15, "int", (1, 200)),
    "followup_after_days": (4, "int", (1, 30)),
    "link_style": ("web", "choice", ("web", "app")),
    "business_hours": ([10, 19], "hours", None),
}


def defaults():
    return {k: (list(v[0]) if isinstance(v[0], list) else v[0]) for k, v in FIELDS.items()}


def load(workspace):
    out = defaults()
    out.update({k: v for k, v in (workspace.settings or {}).items() if k in FIELDS})
    return out


class SettingsError(ValueError):
    pass


def clean(updates, plan):
    """Validate user input. Returns only known, well-formed fields."""
    out = {}
    for key, value in (updates or {}).items():
        if key not in FIELDS:
            continue
        default, kind, extra = FIELDS[key]
        if kind in ("str", "url"):
            value = " ".join(str(value or "").split())[:extra]
            if kind == "url" and value and not value.lower().startswith(("http://", "https://")):
                value = "https://" + value
        elif kind == "choice":
            if value not in extra:
                raise SettingsError(f"{key} must be one of: {', '.join(extra)}")
            if key == "language" and value not in plan.languages:
                raise SettingsError(f"{value} messages are on paid plans. Upgrade to use them.")
        elif kind == "int":
            try:
                value = max(extra[0], min(extra[1], int(value)))
            except (TypeError, ValueError):
                raise SettingsError(f"{key} must be a number")
        elif kind == "bool":
            value = bool(value)
        elif kind == "digits":
            value = "".join(ch for ch in str(value) if ch.isdigit())[:extra] or default
        elif kind == "region":
            value = "".join(ch for ch in str(value) if ch.isalpha())[:2].upper() or default
        elif kind == "hours":
            try:
                start, end = int(value[0]), int(value[1])
            except (TypeError, ValueError, IndexError):
                raise SettingsError("Business hours look wrong")
            start, end = max(0, min(23, start)), max(1, min(24, end))
            value = [start, end if end > start else min(24, start + 1)]
        out[key] = value
    return out


def save(session, workspace, updates):
    plan = plans.for_workspace(workspace)
    current = load(workspace)
    current.update(clean(updates, plan))
    workspace.settings = current
    session.commit()
    return current


@dataclass
class Context:
    """Everything engine/pipeline.py needs to run for one workspace."""
    repo: WorkspaceRepo
    plan: plans.Plan
    settings: dict
    places_key: str
    pagespeed_key: str

    @property
    def store(self):
        return self.repo


def context(session, workspace):
    repo = WorkspaceRepo(session, workspace)
    s = load(workspace)
    if s["language"] not in repo.plan.languages:  # plan was downgraded
        s["language"] = "English"
    s.update({
        "_gemini_key": Config.GEMINI_KEY,
        "gemini_model": Config.GEMINI_MODEL,
        "gemini_fallback_models": Config.GEMINI_FALLBACK_MODELS,
        "gemini_delay_seconds": Config.GEMINI_DELAY_SECONDS,
        "_on_ai_call": repo.on_ai_call,
        "_scope": workspace.id,
    })
    return Context(repo=repo, plan=repo.plan, settings=s, places_key=Config.GOOGLE_PLACES_KEY,
                   pagespeed_key=Config.PAGESPEED_KEY)
