"""Plans and their limits. The single source of truth for pricing pages, enforcement and billing.

A "lead" is one new business saved to your list with its website check and a written message.
Cached results, duplicates and businesses without a phone number are never counted.

Cost check (platform pays Google): one Places call returns up to 20 places and usually yields
5-10 new leads, so a lead costs roughly ₹0.3-0.6 once past Google's free 1,000 calls a month.
`places_calls_month` caps the worst case for each plan.
"""
from dataclasses import dataclass, field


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


ALL_LANGUAGES = ("English", "Hinglish", "Hindi")

PLANS = {
    "free": Plan(
        id="free", name="Free", tagline="Try it on your own city",
        price_monthly=0, price_yearly=0, leads=20, max_per_search=10, concurrent_searches=1,
        places_calls_per_search=3, rewrites=20, places_calls_month=8, languages=("English",),
        highlights=("20 new leads a month", "Website check for every business", "AI-written WhatsApp messages",
                    "Follow-up reminders", "Excel export"),
    ),
    "solo": Plan(
        id="solo", name="Solo", tagline="For freelancers finding clients every week",
        price_monthly=149, price_yearly=1490, leads=120, max_per_search=30, concurrent_searches=1,
        places_calls_per_search=6, rewrites=120, places_calls_month=30, languages=ALL_LANGUAGES,
        highlights=("120 new leads a month", "Messages in English, Hindi and Hinglish", "Up to 30 businesses per search",
                    "120 AI rewrites a month", "Everything in Free"),
    ),
    "pro": Plan(
        id="pro", name="Pro", tagline="For full-time freelancers",
        price_monthly=399, price_yearly=3990, leads=400, max_per_search=80, concurrent_searches=2,
        places_calls_per_search=12, rewrites=400, places_calls_month=90, languages=ALL_LANGUAGES, pagespeed=True,
        highlights=("400 new leads a month", "Google mobile speed score in every check", "Up to 80 businesses per search",
                    "2 searches at once", "Everything in Solo"),
    ),
    "business": Plan(
        id="business", name="Business", tagline="For studios contacting businesses every day",
        price_monthly=999, price_yearly=9990, leads=1200, max_per_search=150, concurrent_searches=3,
        places_calls_per_search=20, rewrites=1200, places_calls_month=250, languages=ALL_LANGUAGES, pagespeed=True,
        highlights=("1,200 new leads a month", "Up to 150 businesses per search", "3 searches at once",
                    "1,200 AI rewrites a month", "Priority email support"),
    ),
}

ORDER = ["free", "solo", "pro", "business"]
PAID = ["solo", "pro", "business"]
INTERVALS = ("monthly", "yearly")


def get(plan_id):
    return PLANS.get(plan_id) or PLANS["free"]


def rank(plan_id):
    return ORDER.index(plan_id) if plan_id in ORDER else 0


def as_dict(plan):
    return {
        "id": plan.id, "name": plan.name, "tagline": plan.tagline,
        "price_monthly": plan.price_monthly, "price_yearly": plan.price_yearly,
        "leads": plan.leads, "max_per_search": plan.max_per_search,
        "concurrent_searches": plan.concurrent_searches, "rewrites": plan.rewrites,
        "languages": list(plan.languages), "pagespeed": plan.pagespeed, "highlights": list(plan.highlights),
    }


# Rows of the comparison table on the pricing page: (label, value per plan)
def comparison():
    rows = [
        ("New leads per month", lambda p: f"{p.leads:,}"),
        ("Businesses per search", lambda p: f"Up to {p.max_per_search}"),
        ("Searches running at once", lambda p: str(p.concurrent_searches)),
        ("AI message rewrites per month", lambda p: f"{p.rewrites:,}"),
        ("Message languages", lambda p: ", ".join(p.languages)),
        ("Website check (no site, broken, mobile, HTTPS...)", lambda p: True),
        ("Google mobile speed score", lambda p: p.pagespeed),
        ("Exact-area search (radius, pincode)", lambda p: True),
        ("One-tap WhatsApp send, follow-ups, do-not-contact list", lambda p: True),
        ("Campaign history and Excel export", lambda p: True),
    ]
    return [(label, [fn(PLANS[k]) for k in ORDER]) for label, fn in rows]
