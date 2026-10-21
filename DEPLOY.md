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
.venv\Scripts\python -m pytest tests -q
powershell -ExecutionPolicy Bypass -File deploy\deploy.ps1
```
The container upgrades the database tables itself on start (`python manage.py migrate`).

## Free address on Cloudflare (optional)
1. Sign up at dash.cloudflare.com → **Workers & Pages** → **Create** → **Worker** → name it `pinpitch` → **Deploy**.
2. **Edit code**, replace everything with `deploy/cloudflare-worker.js`, then **Deploy**.
3. In `.env.production`, set `APP_URL=https://pinpitch.<your-subdomain>.workers.dev`. Keep `TASKS_URL` on the
   run.app address. Redeploy.

## Turning on payments (later)
1. Razorpay KYC (PAN, bank account; a real domain helps approval).
2. Razorpay → Subscriptions → Plans: Solo monthly ₹149 and Solo yearly ₹1,490.
3. Settings → Webhooks: `<APP_URL>/billing/webhook`, tick all `subscription.*` events, and choose a secret.
4. Add to `.env.production`: `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET`, `RAZORPAY_WEBHOOK_SECRET`,
   `RAZORPAY_PLAN_SOLO_MONTHLY`, `RAZORPAY_PLAN_SOLO_YEARLY`. Redeploy. "Coming soon" turns into "Choose Solo".
5. Test with `rzp_test_` keys first, then live keys.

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
