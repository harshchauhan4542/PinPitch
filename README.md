# Outreach Engine

Find local businesses that need a website, see exactly what's wrong with their current one,
and send each owner a personal WhatsApp message in one tap. Built for freelance web designers
and small agencies. Runs on your own computer, uses free Google tiers, and keeps every search,
message and reply saved locally.

## What it does

1. **Find:** "Find *real estate agents* within *2 km* of *Hansi Gate, Bhiwani* and bring me *20* new businesses."
   Pick the exact spot on the map, set a radius, and optionally require a pincode. Businesses outside
   the circle are dropped. Big areas are split into tiles to get more than Google's 60-per-search limit.
2. **Check:** every website is checked for real problems: no website at all, only a Facebook or
   Justdial page, broken or parked site, not mobile friendly, no HTTPS, outdated, no WhatsApp button.
3. **Write:** Gemini writes a short message that reads like a person typed it, using only true facts.
   If Gemini's free limit runs out, backup models and then templates take over.
4. **Send:** tap **Open chat** and WhatsApp opens with the message ready. You press send yourself,
   which keeps your number safe.
5. **Track:** the **History** page lists every search with found, contacted, replied and won counts.
   Open one to update each business's status and note what they replied. Follow-ups come due after 4 days.

## Install (Windows)

1. Install Python 3.10 or newer from https://www.python.org/downloads/ and tick **Add python.exe to PATH**.
2. Double-click **setup.bat** (once).
3. Double-click **start.bat**. The dashboard opens at http://127.0.0.1:5050.
4. Follow the **Get started** checklist: add your two keys and your details in Settings.

Command line equivalents:

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python run.py            # this computer only
.venv\Scripts\python run.py --phone    # also your phone on the same Wi-Fi (set a password first)
.venv\Scripts\python main.py "dentists" 20 --areas "Bhiwani, Haryana"   # no dashboard, writes Excel
```

## Keys you need (both free to start)

- **Google Places key:** Google Cloud console, create a project, enable **Places API (New)**, turn on
  billing (a card is required; the first 1,000 searches a month are free), create an API key and
  restrict it to Places API. The app stops at 900 calls a month by default. Also set a budget alert.
- **Gemini key:** free at https://aistudio.google.com/apikey.

Paste both in **Settings**. They're saved only in the `.env` file on your computer.

## Using it on your phone

1. Settings > Password: set a password.
2. Double-click **start-phone.bat**. It prints an address like `http://192.168.1.5:5050`.
3. Open that address on your phone (same Wi-Fi). Allow Python through Windows Firewall if asked.

To use it away from home, install Tailscale (free) on the computer and phone, and open the
computer's Tailscale address instead.

## Your data

Everything lives in `data/outreach.db` on your computer. **Settings > Your data** downloads a backup
(a .zip) and restores one. Keys are never included in backups.

## Good habits

- Start with 10 to 15 messages a day from a WhatsApp Business number, and grow slowly to 30 or 40.
- Read every message before sending. Send in business hours.
- One follow-up only. "Not interested" adds the number to a do-not-contact list automatically.

## Third-party services

Maps use OpenStreetMap tiles and place search uses Photon (komoot), both free under fair-use
policies meant for light use. If you resell this to many users, switch to a map tile provider
with a plan (MapTiler, Stadia, or similar) by changing the tile URL in `web/static/app.js`.

## Files

```
setup.bat / start.bat / start-phone.bat   one-click install and launch
run.py              dashboard (Flask)
main.py             command-line run, writes exports/leads.xlsx
engine/places.py    Google Places search, exact-area restriction, tiling, caching, call caps
engine/geocode.py   free place lookup (OpenStreetMap / Photon)
engine/audit.py     website checks
engine/drafter.py   Gemini messages, templates, follow-ups
engine/pipeline.py  find > check > write > save (background job)
engine/db.py        SQLite storage, history stats, backup and restore
engine/auth.py      password lock
web/                dashboard (HTML/CSS/JS, Leaflet bundled, no build step)
```
