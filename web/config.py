"""All configuration comes from environment variables (see .env.example and DEPLOY.md)."""
import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")


def _bool(name, default=False):
    v = os.environ.get(name)
    if v is None:
        return default
    return v.strip().lower() in ("1", "true", "yes", "on")


def _int(name, default):
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


def _list(name):
    return [x.strip().lower() for x in os.environ.get(name, "").split(",") if x.strip()]


class Config:
    ENV = os.environ.get("APP_ENV", "development")  # development | production | test
    IS_PROD = ENV == "production"

    BRAND = os.environ.get("BRAND_NAME", "Outreach Engine")
    APP_URL = os.environ.get("APP_URL", "http://127.0.0.1:5050").rstrip("/")
    SECRET_KEY = os.environ.get("SECRET_KEY", "")
    DATABASE_URL = os.environ.get("DATABASE_URL", f"sqlite:///{(ROOT / 'data' / 'saas.db').as_posix()}")
    TIMEZONE = os.environ.get("APP_TIMEZONE", "Asia/Kolkata")

    # Platform API keys: the platform pays for Google and Gemini usage.
    GOOGLE_PLACES_KEY = os.environ.get("GOOGLE_PLACES_KEY", "")
    GEMINI_KEY = os.environ.get("GEMINI_KEY", "")
    PAGESPEED_KEY = os.environ.get("PAGESPEED_KEY", "") or GOOGLE_PLACES_KEY
    GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemma-4-26b-a4b-it")
    GEMINI_FALLBACK_MODELS = [m.strip() for m in os.environ.get(
        "GEMINI_FALLBACK_MODELS", "gemini-flash-latest,gemini-flash-lite-latest").split(",") if m.strip()]
    GEMINI_DELAY_SECONDS = _int("GEMINI_DELAY_SECONDS", 2)

    # Hard safety cap on Google Places calls across ALL customers per month.
    # Google's Enterprise free tier is 1,000 calls a month; above it every call is billed.
    PLATFORM_MONTHLY_PLACES_CAP = _int("PLATFORM_MONTHLY_PLACES_CAP", 900)

    # Background jobs: thread (local dev), cloudtasks (Cloud Run), worker (separate `python manage.py worker`)
    JOB_MODE = os.environ.get("JOB_MODE", "thread")
    JOB_TIME_BUDGET = _int("JOB_TIME_BUDGET", 1500)  # seconds one run may take before it hands off
    TASKS_SECRET = os.environ.get("TASKS_SECRET", "")
    CLOUD_TASKS_QUEUE = os.environ.get("CLOUD_TASKS_QUEUE", "")  # projects/P/locations/L/queues/Q

    # Email: resend | smtp | console
    MAIL_PROVIDER = os.environ.get("MAIL_PROVIDER", "console")
    MAIL_FROM = os.environ.get("MAIL_FROM", "Outreach Engine <hello@example.com>")
    RESEND_API_KEY = os.environ.get("RESEND_API_KEY", "")
    SMTP_HOST = os.environ.get("SMTP_HOST", "")
    SMTP_PORT = _int("SMTP_PORT", 587)
    SMTP_USER = os.environ.get("SMTP_USER", "")
    SMTP_PASSWORD = os.environ.get("SMTP_PASSWORD", "")

    # Razorpay subscriptions
    RAZORPAY_KEY_ID = os.environ.get("RAZORPAY_KEY_ID", "")
    RAZORPAY_KEY_SECRET = os.environ.get("RAZORPAY_KEY_SECRET", "")
    RAZORPAY_WEBHOOK_SECRET = os.environ.get("RAZORPAY_WEBHOOK_SECRET", "")
    RAZORPAY_PLAN_IDS = {
        (plan, interval): os.environ.get(f"RAZORPAY_PLAN_{plan.upper()}_{interval.upper()}", "")
        for plan in ("solo", "pro", "agency") for interval in ("monthly", "yearly")
    }

    ADMIN_EMAILS = _list("ADMIN_EMAILS")
    REQUIRE_EMAIL_VERIFICATION = _bool("REQUIRE_EMAIL_VERIFICATION", True)

    # Business details shown on legal pages and invoices
    LEGAL_NAME = os.environ.get("LEGAL_NAME", "Your Legal Name or Company")
    CONTACT_EMAIL = os.environ.get("CONTACT_EMAIL", "support@example.com")
    CONTACT_ADDRESS = os.environ.get("CONTACT_ADDRESS", "Your registered address, City, State, PIN, India")
    GRIEVANCE_OFFICER = os.environ.get("GRIEVANCE_OFFICER", "")

    # Maps: tiles and place lookup. Swap for a paid provider when traffic grows.
    MAP_TILE_URL = os.environ.get("MAP_TILE_URL", "https://tile.openstreetmap.org/{z}/{x}/{y}.png")
    MAP_ATTRIBUTION = os.environ.get(
        "MAP_ATTRIBUTION", '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>')

    TRUST_PROXY = _bool("TRUST_PROXY", IS_PROD)  # behind Cloud Run / Cloudflare / Caddy
    LOG_LEVEL = os.environ.get("LOG_LEVEL", "INFO")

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
