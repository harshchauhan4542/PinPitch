# Turning on "Continue with Google"

Google sign-in is **already built into the app**. It is switched off only because production has no
Google keys yet. No code changes are needed: just Google Cloud setup and one redeploy. It costs nothing.

## Already in the code
- `backend/web/views/google_auth.py`: the full "Sign in with Google" flow (OpenID Connect with PKCE).
  It checks the state and nonce values and verifies Google's ID token.
- The "Continue with Google" button on the login and signup pages (`frontend/templates/auth/_google.html`).
  It shows only when `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET` are set.
- Database columns `users.google_sub` and `users.has_password`, added by migration `c3a9e5d2b710`.
- How accounts are handled:
  - A new Google user gets a Free account and a welcome email.
  - An existing user who signs in with Google using the same verified email is linked to their existing account.
- Tests: `backend/tests/test_google_and_signout.py` (6 passing).

## Steps

### 1. Consent screen (you, ~10 min)
In Google Cloud Console, open project **pinpitch**, then **Google Auth Platform**:
- **Branding**
  - App name: Pinpitch
  - Support email: pin.pitch.web@gmail.com
  - Home page: `https://pinpitch-419316499701.asia-southeast1.run.app`
  - Privacy policy: `https://pinpitch-419316499701.asia-southeast1.run.app/privacy`
  - Terms: `https://pinpitch-419316499701.asia-southeast1.run.app/terms`
- **Audience**: External, then click **Publish app**. In "Testing" mode only the test users you list can sign in.
- **Data access**: only `openid`, `email`, `profile`. These are basic permissions, so Google doesn't need to review the app.

### 2. OAuth client (you, ~3 min)
Go to **Clients → Create client → Web application**:
- Authorized JavaScript origins: `https://pinpitch-419316499701.asia-southeast1.run.app`
- Authorized redirect URIs:
  - `https://pinpitch-419316499701.asia-southeast1.run.app/auth/google/callback`
  - `http://127.0.0.1:5050/auth/google/callback` (optional, for testing on your computer)

Copy the **Client ID** and **Client secret**.

### 3. Add the keys
Paste them into `.env.production` yourself, not into a chat. For local testing, add them to `.env` too:
```
GOOGLE_CLIENT_ID=....apps.googleusercontent.com
GOOGLE_CLIENT_SECRET=GOCSPX-...
```

### 4. Redeploy
Run `deploy\deploy.ps1`. It already copies every key in `.env.production` to Cloud Run.

### 5. Live test
- [ ] Sign up with a new Google account. You should land on `/app#welcome` with a Free plan.
- [ ] Sign in with Google using an email that already has a password account. It should open that same account.
- [ ] Cancel on Google's screen. You should go back to `/login` with a message.

## Good to know
- **Name on Google's screen**: until your branding is verified, Google may show the web address instead of
  "Pinpitch" and the logo. Sign-in still works. To get the name shown, verify the site in Search Console
  (the app supports this through `GOOGLE_SITE_VERIFICATION`).
- **If the web address changes** (Firebase web.app, workers.dev or a custom domain): add the new
  `<new address>/auth/google/callback` redirect URI in Step 2 and update `APP_URL` in `.env.production`.
  Otherwise Google shows "redirect_uri_mismatch".
