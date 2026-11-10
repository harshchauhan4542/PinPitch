"""Plans and their limits. The single source of truth for pricing pages, enforcement and billing.

A "lead" is one new business without a website, saved to your list with a written message.
Cached results, duplicates and businesses without a phone number are never counted.

Cost check (platform pays Google): one Places call returns up to 20 places and usually yields
5-10 new leads, so a lead costs roughly ₹0.3-0.6 once past Google's free 1,000 calls a month.
`places_calls_month` caps the worst case for each plan.
"""
from dataclasses import dataclass, field, replace


@dataclass(frozen=True)
class Plan:
    id: str
    name: str
    tagline: str
    price_monthly: int  # INR
    price_yearly: int   # INR, billed once a year
    leads: int          # new leads per month
    max_per_search: int
    concurrent_searches: int
    places_calls_per_search: int
    rewrites: int       # AI rewrites per month
    places_calls_month: int  # abuse guard: Google lookups per month (saved results are free)
    languages: tuple = ("English",)
    pagespeed: bool = False
    highlights: tuple = field(default_factory=tuple)
    custom: bool = False  # some limits were set by an admin for this workspace


ALL_LANGUAGES = ("English", "Hinglish", "Hindi")

PLANS = {
    "free": Plan(
        id="free", name="Free", tagline="Try it on your own city",
        price_monthly=0, price_yearly=0, leads=20, max_per_search=10, concurrent_searches=1,
        places_calls_per_search=3, rewrites=20, places_calls_month=100, languages=("English",),
        highlights=("20 new leads a month", "Only businesses with no website", "AI-written WhatsApp messages",
                    "Follow-up reminders", "Excel export"),
    ),
    "solo": Plan(
        id="solo", name="Solo", tagline="For freelancers finding clients every week",
        price_monthly=149, price_yearly=1490, leads=120, max_per_search=30, concurrent_searches=1,
        places_calls_per_search=6, rewrites=120, places_calls_month=100, languages=ALL_LANGUAGES, pagespeed=True,
        highlights=("120 new leads a month", "Messages in English, Hindi and Hinglish", "Up to 30 businesses per search",
                    "120 AI rewrites a month", "Everything in Free"),
    ),
}

ORDER = ["free", "solo"]
PAID = ["solo"]
INTERVALS = ("monthly", "yearly")


def get(plan_id):
    return PLANS.get(plan_id) or PLANS["free"]


# Limits an admin can set for one workspace: field -> (label, lowest, highest)
LIMITS = {
    "leads": ("New leads per month", 0, 10000),
    "max_per_search": ("Businesses per search", 1, 200),
    "places_calls_per_search": ("Google lookups per search", 1, 30),
    "places_calls_month": ("Google lookups per month", 0, 1000),
    "rewrites": ("AI rewrites per month", 0, 5000),
    "concurrent_searches": ("Searches running at once", 1, 5),
}


def clean_limits(raw):
    """Admin form/JSON -> stored overrides. Blank means "use the plan's value"; numbers are clamped."""
    out = {}
    for key, (_, lo, hi) in LIMITS.items():
        value = str((raw or {}).get(key) or "").strip()
        if value:
            out[key] = max(lo, min(hi, int(value)))
    langs = [lang for lang in ALL_LANGUAGES if lang in ((raw or {}).get("languages") or [])]
    if langs:
        out["languages"] = langs
    return out


def for_workspace(ws):
    """The workspace's plan with any limits an admin set for it."""
    plan = get(ws.plan)
    overrides = {k: v for k, v in (ws.limits or {}).items() if k in LIMITS or k == "languages"}
    if not overrides:
        return plan
    if "languages" in overrides:
        overrides["languages"] = tuple(lang for lang in ALL_LANGUAGES if lang in overrides["languages"]) or plan.languages
    return replace(plan, custom=True, **overrides)


def rank(plan_id):
    return ORDER.index(plan_id) if plan_id in ORDER else 0


def as_dict(plan):
    return {
        "id": plan.id, "name": plan.name, "tagline": plan.tagline,
        "price_monthly": plan.price_monthly, "price_yearly": plan.price_yearly,
        "leads": plan.leads, "max_per_search": plan.max_per_search,
        "concurrent_searches": plan.concurrent_searches, "rewrites": plan.rewrites,
        "languages": list(plan.languages), "pagespeed": plan.pagespeed, "highlights": list(plan.highlights),
        "custom": plan.custom,
    }


# Rows of the comparison table on the pricing page: (label, value per plan)
def comparison():
    rows = [
        ("New leads per month", lambda p: f"{p.leads:,}"),
        ("Businesses per search", lambda p: f"Up to {p.max_per_search}"),
        ("Searches running at once", lambda p: str(p.concurrent_searches)),
        ("AI message rewrites per month", lambda p: f"{p.rewrites:,}"),
        ("Message languages", lambda p: ", ".join(p.languages)),
        ("Only businesses with no website (or just a Facebook / Instagram page)", lambda p: True),
        ("Exact-area search (radius, pincode)", lambda p: True),
        ("One-tap WhatsApp send, follow-ups, do-not-contact list", lambda p: True),
        ("Campaign history and Excel export", lambda p: True),
    ]
    return [(label, [fn(PLANS[k]) for k in ORDER]) for label, fn in rows]
