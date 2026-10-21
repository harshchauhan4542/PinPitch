# Deploying Outreach Engine

Two supported setups. Both run the same Docker image.

| | **A. Google Cloud Run (recommended to start)** | **B. Any VPS with Docker** |
|---|---|---|
| Cost at launch | Free tiers cover low traffic | Free on Oracle Cloud Always Free, or about ₹400/month |
| Database | Neon Postgres (free tier) | Postgres container (included) |
| Background searches | Cloud Tasks calls the app | `worker` container |
| HTTPS + custom domain | Cloud Run domain mapping | Caddy (automatic) |

> Why not Vercel or Cloudflare Pages? Vercel's free Hobby plan is for non-commercial use only, and a
> search runs for several minutes, longer than serverless functions are allowed to run. Cloud Run
> allows commercial use on its free tier and requests of up to 60 minutes.

Free-tier limits change. Check the current limits on each provider's pricing page before you launch.

---

## Before either setup

1. **Domain.** Buy one (for example from Cloudflare Registrar, Namecheap or GoDaddy).
2. **Google Places key.** In Google Cloud console, enable **Places API (New)**, create an API key and
   restrict it to Places API. Set a **budget alert** in Billing. The app stops itself at
   `PLATFORM_MONTHLY_PLACES_CAP` calls per month (default 900, under Google's 1,000 free calls).
3. **Gemini key.** From https://aistudio.google.com/apikey. The free tier has daily limits; when they run out,
   messages fall back to templates. Move to the paid tier once you have paying customers, because Google may
   use free-tier prompts to improve its products.
4. **Email (Resend).** Sign up at resend.com, add your domain, add the DNS records it shows you, and create an
   API key. `MAIL_FROM` must use that domain.
5. **Razorpay.** See "Razorpay setup" below. You can launch with billing off: leave the `RAZORPAY_*` values
   empty and paid plans show "payments aren't set up yet".
6. **Secrets.** Generate two random values:
   `python -c "import secrets;print(secrets.token_hex(32))"`, one for `SECRET_KEY` and one for `TASKS_SECRET`.

---

## A. Google Cloud Run + Neon

### 1. Database (Neon)
Create a project at neon.tech in the **AWS Asia Pacific (Singapore)** region. Copy the connection string,
for example `postgresql://user:pass@ep-xxx.ap-southeast-1.aws.neon.tech/neondb?sslmode=require`.
That's your `DATABASE_URL`.

### 2. Google Cloud project
Use `asia-southeast1` (Singapore). It supports Cloud Run domain mappings and is close to Neon.

```bash
gcloud config set project YOUR_PROJECT_ID
gcloud services enable run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com \
  cloudtasks.googleapis.com cloudscheduler.googleapis.com secretmanager.googleapis.com
REGION=asia-southeast1

# Queue for background searches
gcloud tasks queues create searches --location=$REGION --max-attempts=3 --max-concurrent-dispatches=5

# Service account the app runs as, allowed to create tasks
gcloud iam service-accounts create outreach-app
SA=outreach-app@YOUR_PROJECT_ID.iam.gserviceaccount.com
gcloud projects add-iam-policy-binding YOUR_PROJECT_ID --member=serviceAccount:$SA --role=roles/cloudtasks.enqueuer
gcloud iam service-accounts add-iam-policy-binding $SA --member=serviceAccount:$SA --role=roles/iam.serviceAccountUser

# Secrets (repeat for each secret value)
printf '%s' 'postgresql://...'  | gcloud secrets create DATABASE_URL --data-file=-
printf '%s' 'your-secret-key'   | gcloud secrets create SECRET_KEY --data-file=-
printf '%s' 'your-tasks-secret' | gcloud secrets create TASKS_SECRET --data-file=-
printf '%s' 'AIza...'           | gcloud secrets create GOOGLE_PLACES_KEY --data-file=-
printf '%s' 'AIza...'           | gcloud secrets create GEMINI_KEY --data-file=-
printf '%s' 're_...'            | gcloud secrets create RESEND_API_KEY --data-file=-
printf '%s' '...'               | gcloud secrets create RAZORPAY_KEY_SECRET --data-file=-
printf '%s' '...'               | gcloud secrets create RAZORPAY_WEBHOOK_SECRET --data-file=-
for s in DATABASE_URL SECRET_KEY TASKS_SECRET GOOGLE_PLACES_KEY GEMINI_KEY RESEND_API_KEY RAZORPAY_KEY_SECRET RAZORPAY_WEBHOOK_SECRET; do
  gcloud secrets add-iam-policy-binding $s --member=serviceAccount:$SA --role=roles/secretmanager.secretAccessor
done
```

### 3. Deploy
From the project folder:

```bash
gcloud run deploy outreach --source . --region=$REGION --service-account=$SA \
  --allow-unauthenticated --timeout=1800 --concurrency=20 --cpu=1 --memory=512Mi \
  --min-instances=0 --max-instances=3 \
  --set-env-vars=APP_ENV=production,APP_URL=https://yourdomain.com,JOB_MODE=cloudtasks,TRUST_PROXY=1,\
CLOUD_TASKS_QUEUE=projects/YOUR_PROJECT_ID/locations/$REGION/queues/searches,MAIL_PROVIDER=resend,\
MAIL_FROM="Outreach Engine <hello@yourdomain.com>",ADMIN_EMAILS=you@example.com,\
RAZORPAY_KEY_ID=rzp_live_xxx,RAZORPAY_PLAN_SOLO_MONTHLY=plan_xxx,RAZORPAY_PLAN_SOLO_YEARLY=plan_xxx,\
RAZORPAY_PLAN_PRO_MONTHLY=plan_xxx,RAZORPAY_PLAN_PRO_YEARLY=plan_xxx,RAZORPAY_PLAN_AGENCY_MONTHLY=plan_xxx,\
RAZORPAY_PLAN_AGENCY_YEARLY=plan_xxx,LEGAL_NAME="Your Name",CONTACT_EMAIL=support@yourdomain.com,\
CONTACT_ADDRESS="Your address",GRIEVANCE_OFFICER="Your Name" \
  --set-secrets=DATABASE_URL=DATABASE_URL:latest,SECRET_KEY=SECRET_KEY:latest,TASKS_SECRET=TASKS_SECRET:latest,\
GOOGLE_PLACES_KEY=GOOGLE_PLACES_KEY:latest,GEMINI_KEY=GEMINI_KEY:latest,RESEND_API_KEY=RESEND_API_KEY:latest,\
RAZORPAY_KEY_SECRET=RAZORPAY_KEY_SECRET:latest,RAZORPAY_WEBHOOK_SECRET=RAZORPAY_WEBHOOK_SECRET:latest
```

The container creates and upgrades the database tables when it starts (`RUN_MIGRATIONS=1`, the default).
The app refuses to start in production if `SECRET_KEY`, `DATABASE_URL`, `APP_URL` or the job and email
settings are unsafe or missing, and the error names what to fix.

### 4. Recovery job
This restarts any search that a redeploy interrupted:

```bash
gcloud scheduler jobs create http outreach-recover --location=$REGION --schedule="*/10 * * * *" \
  --uri=https://yourdomain.com/internal/recover --http-method=POST --headers=X-Task-Secret=YOUR_TASKS_SECRET
```

### 5. Custom domain
```bash
gcloud beta run domain-mappings create --service=outreach --domain=yourdomain.com --region=$REGION
```
Add the DNS records it prints at your domain registrar. HTTPS is issued automatically within about 15 to 60
minutes. If you use Cloudflare DNS, set those records to **DNS only** (grey cloud).

Alternative: put **Firebase Hosting** in front, with a rewrite of `**` to the Cloud Run service, and connect
the domain in Firebase.

### 6. Check it
- `https://yourdomain.com/healthz` returns `{"ok": true}`.
- Sign up with an address in `ADMIN_EMAILS`, confirm your email, then open `/admin`.
- Run a search for **2 or 3** businesses and watch it complete.

---

## B. VPS with Docker Compose

```bash
git clone <your repo> outreach && cd outreach
cp .env.example .env    # set APP_ENV=production, APP_URL=https://DOMAIN, DOMAIN, POSTGRES_PASSWORD,
                        # SECRET_KEY, keys, MAIL_*, RAZORPAY_*, ADMIN_EMAILS, legal details
docker compose up -d --build
```

Point the domain's A record at the server first, so Caddy can get the certificate. Open ports 80 and 443.
Back up nightly with `deploy/backup.sh` from cron, and copy the backups off the server.

---

## Razorpay setup

1. Create an account at razorpay.com and finish KYC. Your website must show the Terms, Privacy, Refunds and
   Contact pages; they're already built. Fill in `LEGAL_NAME`, `CONTACT_EMAIL`, `CONTACT_ADDRESS` and
   `GRIEVANCE_OFFICER`, and have a lawyer review the legal pages before launch.
2. **Subscriptions > Plans:** create six plans, priced to match `web/plans.py`:

   | Plan | Monthly | Yearly |
   |---|---|---|
   | Solo | ₹699 (period monthly, interval 1) | ₹6,990 (period yearly, interval 1) |
   | Pro | ₹1,799 | ₹17,990 |
   | Agency | ₹4,499 | ₹44,990 |

   Copy each `plan_...` id into the matching `RAZORPAY_PLAN_*` variable.
3. **Settings > Webhooks:** URL `https://yourdomain.com/billing/webhook`. Choose a secret (put the same value
   in `RAZORPAY_WEBHOOK_SECRET`) and tick every `subscription.*` event.
4. Test end to end with `rzp_test_` keys and test plans first, then switch to live keys and live plans.
5. **GST:** registration is required once turnover passes the threshold (₹20 lakh for most services). After
   that, decide whether your prices include GST, and update the pricing note in
   `web/templates/site/_pricing.html`.

To change prices or limits, edit `web/plans.py` (it drives the website, the app and the limits), then create
matching new Razorpay plans.

---

## Running costs to watch

- **Google Places** is the main cost. Each search page costs one call, and each call returns up to 20
  businesses. Saved results and duplicates cost nothing. The `/admin` page shows this month's calls against
  your cap.
- **Gemini:** small per message on the paid tier.
- **Maps:** the default OpenStreetMap tiles are for light use only. Before real traffic, switch `MAP_TILE_URL`
  to a provider with a commercial plan.

## Environment variables

Every variable is listed and explained in `.env.example`.
