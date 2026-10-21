# Deploying Pinpitch

Current free setup:

| Piece | Service | Notes |
|---|---|---|
| App | Google Cloud Run, project `pinpitch`, region `asia-southeast1` (Singapore) | Scales to zero; free tier |
| Background searches | Cloud Tasks queue `searches` | Calls `/internal/searches/<id>/run` with `TASKS_SECRET` |
| Database | Neon Postgres, Singapore | Free tier, 0.5 GB |
| Email | Gmail SMTP as pin.pitch.web@gmail.com | App password; about 500 emails a day |
| Address | `*.run.app`, optionally `pinpitch.workers.dev` through `deploy/cloudflare-worker.js` | Free |
| Payments | Razorpay (off until configured) | Solo shows "Coming soon" |

All live settings are in `.env.production`, which is never committed.

## Deploy a new version
```powershell
.venv\Scripts\python -m pytest backend\tests -q
powershell -ExecutionPolicy Bypass -File deploy\deploy.ps1
```
The container upgrades the database tables itself on start (`python manage.py migrate`).

## Free address on Cloudflare (optional)
1. Sign up at dash.cloudflare.com → **Workers & Pages** → **Create** → **Worker** → name it `pinpitch` → **Deploy**.
2. **Edit code**, replace everything with `deploy/cloudflare-worker.js`, then **Deploy**.
3. In `.env.production`, set `APP_URL=https://pinpitch.<your-subdomain>.workers.dev`. Keep `TASKS_URL` on the
   run.app address. Redeploy.

## Turning on payments
The code is done (`backend/web/billing.py`); only Razorpay settings are missing.

**Before applying:** fill in `LEGAL_NAME`, `CONTACT_EMAIL`, `CONTACT_ADDRESS`, `GRIEVANCE_OFFICER` in
`.env.production` and redeploy. Razorpay's reviewers open your site and check for pricing, terms, privacy,
refund and contact pages with your real name and address. All of them exist already.

**Test mode (no KYC needed):**
1. Sign up at dashboard.razorpay.com (Individual / Proprietorship). Stay in **Test Mode**.
2. Account & Settings → API Keys → generate `rzp_test_...` key id and secret.
3. Subscriptions → Plans → create Solo monthly (₹149, every 1 month) and Solo yearly (₹1,490, every 12 months).
   Copy each `plan_...` id.
4. Account & Settings → Webhooks → Add: URL `<APP_URL>/billing/webhook`, a long random secret, and tick every
   `subscription.*` event.
5. `.env.production`: `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET`, `RAZORPAY_WEBHOOK_SECRET`,
   `RAZORPAY_PLAN_SOLO_MONTHLY`, `RAZORPAY_PLAN_SOLO_YEARLY`. Redeploy. "Coming soon" becomes "Choose Solo".
6. On the live site, buy Solo with UPI `success@razorpay` (or a recurring test card from Razorpay's
   "Test Card Details" docs page; not every test card supports subscriptions). Check that the
   plan switches to Solo, that the webhook shows "200" under Webhooks, then cancel and check that it ends.

**Live mode:** complete KYC (PAN, bank account, address proof, website). Ask support to enable
**Subscriptions** if the menu is locked. Switch to Live Mode, then repeat steps 2 to 5 with `rzp_live_` keys
(plans and webhooks are separate in live mode). Redeploy.

## Costs to watch
- **Google Places** is the only thing that can cost money: about ₹3 per call past 1,000 calls a month. The app
  stops itself at `PLATFORM_MONTHLY_PLACES_CAP` (900). `/admin` shows this month's count. Keep the billing
  budget alerts on.
- **Free tiers:** Cloud Run, Cloud Tasks, Cloud Scheduler (3 jobs), Artifact Registry (0.5 GB) and Neon (0.5 GB).
  Old container images can be deleted in Artifact Registry if storage grows.

## Backups
Neon's free plan keeps only a short restore history. Back up weekly:
```powershell
# needs pg_dump (PostgreSQL client tools)
pg_dump "<DATABASE_URL from .env.production>" -Fc -f pinpitch-backup.dump
```
