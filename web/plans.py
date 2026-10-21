"""Plans and their limits. The single source of truth for pricing pages, enforcement and billing.

A "lead" is one new business saved to your list with its website check and a written message.
Cached results, duplicates and businesses without a phone number are never counted.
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
    seats: int
    max_per_search: int
    concurrent_searches: int
    places_calls_per_search: int
    rewrites: int       # AI rewrites per month
    places_calls_month: int  # abuse guard: Google lookups per month (cache hits are free)
    languages: tuple = ("English",)
    pagespeed: bool = False
    highlights: tuple = field(default_factory=tuple)


ALL_LANGUAGES = ("English", "Hinglish", "Hindi")

PLANS = {
    "free": Plan(
        id="free", name="Free", tagline="Try it on your own city",
        price_monthly=0, price_yearly=0, leads=30, seats=1, max_per_search=15, concurrent_searches=1,
        places_calls_per_search=3, rewrites=30, places_calls_month=12, languages=("English",),
        highlights=("30 new leads a month", "Website check for every business", "AI-written WhatsApp messages",
                    "Follow-up reminders", "Excel export"),
    ),
    "solo": Plan(
        id="solo", name="Solo", tagline="For freelancers finding clients every week",
        price_monthly=699, price_yearly=6990, leads=300, seats=1, max_per_search=60, concurrent_searches=1,
        places_calls_per_search=9, rewrites=300, places_calls_month=100, languages=ALL_LANGUAGES,
        highlights=("300 new leads a month", "Messages in English, Hindi and Hinglish", "Up to 60 businesses per search",
                    "300 AI rewrites a month", "Everything in Free"),
    ),
    "pro": Plan(
        id="pro", name="Pro", tagline="For full-time freelancers and studios",
        price_monthly=1799, price_yearly=17990, leads=1200, seats=2, max_per_search=150, concurrent_searches=2,
        places_calls_per_search=15, rewrites=1500, places_calls_month=400, languages=ALL_LANGUAGES, pagespeed=True,
        highlights=("1,200 new leads a month", "2 team seats", "Google mobile speed score in every check",
                    "Up to 150 businesses per search", "2 searches at once"),
    ),
    "agency": Plan(
        id="agency", name="Agency", tagline="For agencies with a sales team",
        price_monthly=4499, price_yearly=44990, leads=4000, seats=5, max_per_search=200, concurrent_searches=3,
        places_calls_per_search=20, rewrites=5000, places_calls_month=1300, languages=ALL_LANGUAGES, pagespeed=True,
        highlights=("4,000 new leads a month", "5 team seats in one shared workspace", "3 searches at once",
                    "Up to 200 businesses per search", "Priority email support"),
    ),
}

ORDER = ["free", "solo", "pro", "agency"]
PAID = ["solo", "pro", "agency"]
INTERVALS = ("monthly", "yearly")


def get(plan_id):
    return PLANS.get(plan_id) or PLANS["free"]


def rank(plan_id):
    return ORDER.index(plan_id) if plan_id in ORDER else 0


def as_dict(plan):
    return {
        "id": plan.id, "name": plan.name, "tagline": plan.tagline,
        "price_monthly": plan.price_monthly, "price_yearly": plan.price_yearly,
        "leads": plan.leads, "seats": plan.seats, "max_per_search": plan.max_per_search,
        "concurrent_searches": plan.concurrent_searches, "rewrites": plan.rewrites,
        "languages": list(plan.languages), "pagespeed": plan.pagespeed, "highlights": list(plan.highlights),
    }


# Rows of the comparison table on the pricing page: (label, value per plan)
def comparison():
    rows = [
        ("New leads per month", lambda p: f"{p.leads:,}"),
        ("Businesses per search", lambda p: f"Up to {p.max_per_search}"),
        ("Searches running at once", lambda p: str(p.concurrent_searches)),
        ("Team seats", lambda p: str(p.seats)),
        ("AI message rewrites per month", lambda p: f"{p.rewrites:,}"),
        ("Message languages", lambda p: ", ".join(p.languages)),
        ("Website check (no site, broken, mobile, HTTPS...)", lambda p: True),
        ("Google mobile speed score", lambda p: p.pagespeed),
        ("Exact-area search (radius, pincode)", lambda p: True),
        ("One-tap WhatsApp send, follow-ups, do-not-contact list", lambda p: True),
        ("Campaign history and Excel export", lambda p: True),
    ]
    return [(label, [fn(PLANS[k]) for k in ORDER]) for label, fn in rows]
