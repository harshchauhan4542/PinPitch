# Pinpitch worklog

## 2026-10-25

### Done (pushed to GitHub, not yet deployed)
- `2e73e26` Searches only keep businesses with no website of their own (a Facebook/Instagram/Linktree page,
  a Justdial/IndiaMART listing or a dead business.site page still counts as "no website").
- `2e73e26` Email codes (OTP) made reliable: earlier codes keep working for 10 minutes, failed sends are
  retried 3 times and reported instead of silently "sent".
- `2e73e26` Admin can set custom limits for one user: /admin -> Limits column -> Set limits.
- `1cab9f2` Excel export cut to 7 columns (Business name, Phone number, Outreach message, WhatsApp link,
  Website status, Contacted, Interested) with colour-coded dropdowns and a green header.

### To do
- [ ] **Deploy** the changes above: run `deploy\deploy.ps1` (the new `workspaces.limits` column is added
      automatically on start). Then run one live search for 2-3 businesses to check the no-website filter.
- [ ] **Shorter website address** (`pinpitch.run.app` is not possible: Google assigns run.app names).
      Free options:
  - [ ] **https://pinpitch.web.app** via Firebase Hosting in front of Cloud Run (recommended).
        Check the name is free. Rename the session cookie `oe_session` -> `__session` (Firebase drops
        other cookies; everyone is signed out once). Update `APP_URL` in `.env.production` and the
        Google sign-in redirect URL in Google Cloud Console. Redeploy.
  - [ ] Or **https://pinpitch.\<name\>.workers.dev**: paste `deploy/cloudflare-worker.js` into a Cloudflare
        Worker, then update `APP_URL` and the Google sign-in redirect URL. No code changes.
  - [ ] Later, once there are paying users: buy a real domain (e.g. pinpitch.in, about Rs 500-800 a year).
- [ ] Fewer leads per search now that sites with websites are left out: watch whether the per-search Google
      lookup limits (Free 3, Solo 6 in `backend/web/plans.py`) need raising.
