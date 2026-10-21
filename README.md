# Pinpitch

Find local businesses that need a website, see exactly what's wrong with their current one, and
message each owner on WhatsApp in one tap. Built for freelance web designers in India.

**Live:** https://pinpitch-419316499701.asia-southeast1.run.app

## How it works
1. **Find:** search Google Maps for a business type in a city, or within a radius of a map pin.
2. **Check:** each business's website is opened and checked (no site, social page only, broken, not mobile
   friendly, no HTTPS, outdated, no WhatsApp button, slow...).
3. **Write:** Gemini writes a short, honest WhatsApp message (English, Hindi or Hinglish); templates are the fallback.
4. **Send:** "Open in WhatsApp" with the message ready. The user presses send, so their number stays safe.
5. **Track:** statuses, replies, follow-ups, do-not-contact list, campaigns, Excel export.

## Plans
| | Free | Solo |
|---|---|---|
| Price | ₹0 | ₹149 a month (₹1,490 a year) |
| New leads per month | 20 | 120 |
| Businesses per search | 10 | 30 |
| Languages | English | English, Hindi, Hinglish |
| Google mobile speed score | – | ✓ |

All limits live in `web/plans.py`. Until Razorpay is set up, Solo shows "Coming soon" and you can give it to
users for free from `/admin`.

## Accounts
- **Sign up** → a 6-digit code is emailed → enter it → onboarding. Unconfirmed accounts can't use the app.
- **Forgot password** → a 6-digit code is emailed → code + new password. Codes last 10 minutes and allow 5 tries.
- **Continue with Google** appears when `GOOGLE_CLIENT_ID`/`GOOGLE_CLIENT_SECRET` are set (no code needed).
- **Admin:** accounts in `ADMIN_EMAILS` only see `/admin` (users, plans, usage, Google spend, email previews).
- **Testers:** `PLAN_GRANTS=email:solo` gives that account Solo for free.
- Every query is scoped to the signed-in user's workspace: no user can see another's data.

## Project layout
```
engine/            Business logic: Google Places search, website audit, message writing, scoring, Excel export
web/               Flask app
  views/           site (public pages), auth, api (dashboard JSON), account, admin, internal (jobs, health)
  templates/       site/, auth/, app/ (dashboard shell), admin/
  static/          CSS, JS, logo, Leaflet map library
  models.py        Database tables          repo.py      Workspace-scoped queries (data isolation)
  plans.py         Plans and limits         billing.py   Razorpay subscriptions and webhooks
  jobs.py          Background searches      security.py  Sessions, CSRF, rate limits, headers
  config.py        Settings from environment variables
migrations/        Database schema changes (Alembic)
tests/             Automated tests (Google is mocked; no real API calls)
deploy/            deploy.ps1 (Cloud Run), cloudflare-worker.js (free workers.dev address)
manage.py          Admin commands     run.py   Local server     wsgi.py   Production server entry
```

## Run locally (Windows PowerShell)
```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements-dev.txt
copy .env.example .env          # add GOOGLE_PLACES_KEY and GEMINI_KEY
.venv\Scripts\python run.py     # http://127.0.0.1:5050
```
Locally, emails aren't sent: the confirmation link is printed in the terminal.

## Common commands
```powershell
.venv\Scripts\python -m pytest tests -q                              # run the tests
.venv\Scripts\python manage.py set-plan someone@example.com solo     # give a user Solo for free
powershell -ExecutionPolicy Bypass -File deploy\deploy.ps1          # deploy the current code to Cloud Run
```

Deployment and launch steps: [DEPLOY.md](DEPLOY.md). All settings: [.env.example](.env.example).
