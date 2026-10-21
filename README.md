# Outreach Engine

A SaaS for freelance web designers and small agencies: find local businesses on Google Maps, check each
website for real problems, get a short, honest WhatsApp message for each owner, and send it in one tap.
Sending stays manual (wa.me links), which keeps users' WhatsApp numbers safe.

## What's inside

| Part | Where |
|---|---|
| Website: landing page, pricing, legal pages | `web/templates/site/`, `web/static/site.css` |
| Sign up, sign in, email verification, password reset, invites | `web/views/auth.py` |
| Dashboard: overview, find, campaigns, leads, send, settings, team, billing, account | `web/templates/app/app.html`, `web/static/app.js` |
| JSON API (every query scoped to the user's workspace) | `web/views/api.py`, `web/repo.py` |
| Plans and limits (single source of truth) | `web/plans.py` |
| Razorpay subscriptions and webhooks | `web/billing.py` |
| Background searches (thread, Cloud Tasks or worker) | `web/jobs.py` |
| Search, website checks, message writing, scoring | `engine/` |
| Operator console | `/admin` (accounts listed in `ADMIN_EMAILS`) |
| Database models and migrations | `web/models.py`, `migrations/` |

## Run it locally (Windows, PowerShell)

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements-dev.txt
copy .env.example .env      # then add GOOGLE_PLACES_KEY (and GEMINI_KEY)
.venv\Scripts\python run.py # http://127.0.0.1:5050
```

Locally, emails aren't sent. The verification link is printed in the terminal, so open it from there.

## Tests

```powershell
.venv\Scripts\python -m pytest tests -q
```

The 62 tests mock Google, so they make no real API calls. They cover workspace isolation, plan limits,
billing signatures and webhooks, resumable jobs, auth flows, and the private-address and Excel-formula
protections. To run them against Postgres, set `TEST_DATABASE_URL=postgresql://...`.

## Deploy

See [DEPLOY.md](DEPLOY.md): Google Cloud Run with Neon Postgres (free tiers), or any VPS with Docker Compose.
Every setting is documented in [.env.example](.env.example).
