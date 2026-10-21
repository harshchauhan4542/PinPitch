# Outreach Engine: commands

Run these in PowerShell.

## Start it locally

```powershell
cd "C:\Users\harsh\Downloads\Claude\Outreach Engine"
.venv\Scripts\python run.py
```

The app opens at http://127.0.0.1:5050. Press **Ctrl+C** to stop it.
Sign up there. The email confirmation link is printed in this PowerShell window, so open it from there.

## Make yourself admin

Put your email in `.env` as `ADMIN_EMAILS=you@example.com`, restart, then open http://127.0.0.1:5050/admin.

## Give your own account a paid plan (no payment)

```powershell
.venv\Scripts\python manage.py set-plan you@example.com pro
```

## Run the tests

```powershell
.venv\Scripts\python -m pytest tests -q
```

Deployment commands are in `DEPLOY.md`.
