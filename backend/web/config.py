"""All configuration comes from environment variables (see .env.example and DEPLOY.md)."""
import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent  # backend/
PROJECT_ROOT = ROOT.parent  # holds .env, data/, exports/ and frontend/
FRONTEND = PROJECT_ROOT / "frontend"
load_dotenv(PROJECT_ROOT / ".env")


def _str(name, default=""):
    """Empty values count as unset, so a blank line in .env never overrides a default."""
    v = os.environ.get(name, "").strip()
    return v or default


def _bool(name, default=False):
    v = os.environ.get(name, "").strip()
    if not v:
        return default
    return v.lower() in ("1", "true", "yes", "on")


def _int(name, default):
    try:
        return int(os.environ.get(name, "").strip() or default)
    except (TypeError, ValueError):
        return default


def _list(name):
    return [x.strip().lower() for x in os.environ.get(name, "").split(",") if x.strip()]


class Config:
    ENV = _str("APP_ENV", "development")  # development | production | test
    IS_PROD = ENV == "production"

    BRAND = _str("BRAND_NAME", "Pinpitch")
    APP_URL = _str("APP_URL", "http://127.0.0.1:5050").rstrip("/")
    SECRET_KEY = _str("SECRET_KEY")
    DATABASE_URL = _str("DATABASE_URL", f"sqlite:///{(PROJECT_ROOT / 'data' / 'saas.db').as_posix()}")
    TIMEZONE = _str("APP_TIMEZONE", "Asia/Kolkata")

    # Platform API keys: the platform pays for Google and Gemini usage.
    GOOGLE_PLACES_KEY = _str("GOOGLE_PLACES_KEY")
    GEMINI_KEY = _str("GEMINI_KEY")
    PAGESPEED_KEY = _str("PAGESPEED_KEY") or GOOGLE_PLACES_KEY
    GEMINI_MODEL = _str("GEMINI_MODEL", "gemma-4-26b-a4b-it")
    GEMINI_FALLBACK_MODELS = [m.strip() for m in _str(
        "GEMINI_FALLBACK_MODELS", "gemini-flash-latest,gemini-flash-lite-latest").split(",") if m.strip()]
    GEMINI_DELAY_SECONDS = _int("GEMINI_DELAY_SECONDS", 2)

    # Hard safety cap on Google Places calls across ALL customers per month.
    # Google's Enterprise free tier is 1,000 calls a month; above it every call is billed.
    PLATFORM_MONTHLY_PLACES_CAP = _int("PLATFORM_MONTHLY_PLACES_CAP", 900)
    # Days a Google result is reused for every customer. Google allows at most 30 for coordinates.
    PLACES_CACHE_DAYS = max(1, min(30, _int("PLACES_CACHE_DAYS", 30)))

    # Background jobs: thread (local dev), cloudtasks (Cloud Run), worker (separate `python manage.py worker`)
    JOB_MODE = _str("JOB_MODE", "thread")
    JOB_TIME_BUDGET = _int("JOB_TIME_BUDGET", 1500)  # seconds one run may take before it hands off
    TASKS_SECRET = _str("TASKS_SECRET")
    CLOUD_TASKS_QUEUE = _str("CLOUD_TASKS_QUEUE")
    # Where Cloud Tasks sends job requests: the Cloud Run URL itself, not a proxy in front of it.
    TASKS_URL = _str("TASKS_URL", APP_URL).rstrip("/")  # projects/P/locations/L/queues/Q

    # Email: resend | smtp | console
    MAIL_PROVIDER = _str("MAIL_PROVIDER", "console")
    MAIL_FROM = _str("MAIL_FROM", "Pinpitch <pin.pitch.web@gmail.com>")
    RESEND_API_KEY = _str("RESEND_API_KEY")
    SMTP_HOST = _str("SMTP_HOST")
    SMTP_PORT = _int("SMTP_PORT", 587)
    SMTP_USER = _str("SMTP_USER")
    SMTP_PASSWORD = _str("SMTP_PASSWORD")

    # Razorpay subscriptions
    RAZORPAY_KEY_ID = _str("RAZORPAY_KEY_ID")
    RAZORPAY_KEY_SECRET = _str("RAZORPAY_KEY_SECRET")
    RAZORPAY_WEBHOOK_SECRET = _str("RAZORPAY_WEBHOOK_SECRET")
    RAZORPAY_PLAN_IDS = {
        (plan, interval): _str(f"RAZORPAY_PLAN_{plan.upper()}_{interval.upper()}")
        for plan in ("solo",) for interval in ("monthly", "yearly")
    }

    # These accounts can ONLY use the admin panel (they can't run searches or use the app).
    ADMIN_EMAILS = _list("ADMIN_EMAILS")
    # Plans given for free to specific emails, applied when the account is created or signs in.
    # Format: "a@example.com:solo,b@example.com:solo"
    PLAN_GRANTS = dict(x.split(":", 1) for x in _list("PLAN_GRANTS") if ":" in x)

    # "Continue with Google" (Google Cloud > Google Auth Platform > Clients). Empty = button hidden.
    GOOGLE_CLIENT_ID = _str("GOOGLE_CLIENT_ID")
    GOOGLE_CLIENT_SECRET = _str("GOOGLE_CLIENT_SECRET")
    # Google Search Console "HTML tag" verification code, to prove you own the site's address.
    GOOGLE_SITE_VERIFICATION = _str("GOOGLE_SITE_VERIFICATION")
    REQUIRE_EMAIL_VERIFICATION = _bool("REQUIRE_EMAIL_VERIFICATION", True)

    # Business details shown on legal pages and invoices
    LEGAL_NAME = _str("LEGAL_NAME", "Your Legal Name or Company")
    CONTACT_EMAIL = _str("CONTACT_EMAIL", "pin.pitch.web@gmail.com")
    CONTACT_ADDRESS = _str("CONTACT_ADDRESS", "Your registered address, City, State, PIN, India")
    GRIEVANCE_OFFICER = _str("GRIEVANCE_OFFICER")

    # Maps: tiles and place lookup. Swap for a paid provider when traffic grows.
    MAP_TILE_URL = _str("MAP_TILE_URL", "https://tile.openstreetmap.org/{z}/{x}/{y}.png")
    MAP_ATTRIBUTION = _str(
        "MAP_ATTRIBUTION", '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>')

    TRUST_PROXY = _bool("TRUST_PROXY", IS_PROD)  # behind Cloud Run / Cloudflare / Caddy
    LOG_LEVEL = _str("LOG_LEVEL", "INFO")

    @classmethod
    def billing_enabled(cls):
        return bool(cls.RAZORPAY_KEY_ID and cls.RAZORPAY_KEY_SECRET)

    @classmethod
    def validate(cls):
        """Refuse to start in production with unsafe settings."""
        problems = []
        if cls.IS_PROD:
            if len(cls.SECRET_KEY) < 32:
                problems.append("SECRET_KEY must be set to a random string of at least 32 characters.")
            if cls.DATABASE_URL.startswith("sqlite"):
                problems.append("DATABASE_URL must point to Postgres in production.")
            if not cls.APP_URL.startswith("https://"):
                problems.append("APP_URL must start with https:// in production.")
            if cls.JOB_MODE == "cloudtasks" and not (cls.TASKS_SECRET and cls.CLOUD_TASKS_QUEUE):
                problems.append("JOB_MODE=cloudtasks needs TASKS_SECRET and CLOUD_TASKS_QUEUE.")
            if cls.MAIL_PROVIDER == "console":
                problems.append("MAIL_PROVIDER must be resend or smtp in production.")
            if cls.billing_enabled() and not cls.RAZORPAY_WEBHOOK_SECRET:
                problems.append("RAZORPAY_WEBHOOK_SECRET is required when Razorpay is enabled.")
        if problems:
            raise RuntimeError("Configuration problems:\n  - " + "\n  - ".join(problems))
