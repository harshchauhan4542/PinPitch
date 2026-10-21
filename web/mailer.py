"""Transactional email: verification, password reset, team invites.

MAIL_PROVIDER=resend   Resend HTTP API (free tier: 3,000 emails a month)
MAIL_PROVIDER=smtp     any SMTP server (Brevo, Zoho, Gmail app password)
MAIL_PROVIDER=console  print to the log (local development)
"""
import html
import logging
import smtplib
import threading
from email.message import EmailMessage

import requests

from .config import Config

log = logging.getLogger("mail")


def _layout(title, intro, button_text, button_url, outro=""):
    b = html.escape(Config.BRAND)
    return f"""<!doctype html><html><body style="margin:0;background:#F6F5F1;font-family:Segoe UI,Helvetica,Arial,sans-serif;color:#17171A">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr><td align="center" style="padding:32px 16px">
<table role="presentation" width="100%" style="max-width:520px;background:#fff;border:1px solid #E7E5DF;border-radius:12px">
<tr><td style="padding:28px 32px">
<p style="margin:0 0 20px;font-weight:700;font-size:15px">{b}</p>
<h1 style="margin:0 0 12px;font-size:22px;line-height:1.3">{html.escape(title)}</h1>
<p style="margin:0 0 22px;font-size:15px;line-height:1.6;color:#45464D">{html.escape(intro)}</p>
<p style="margin:0 0 22px"><a href="{html.escape(button_url)}" style="display:inline-block;background:#17171A;color:#fff;text-decoration:none;font-weight:600;padding:12px 20px;border-radius:8px">{html.escape(button_text)}</a></p>
<p style="margin:0;font-size:13px;line-height:1.6;color:#6E6F78">{html.escape(outro)}<br>If the button doesn't work, paste this link into your browser:<br><span style="word-break:break-all">{html.escape(button_url)}</span></p>
</td></tr></table>
<p style="font-size:12px;color:#8A8B93;margin:16px 0 0">{html.escape(Config.LEGAL_NAME)} · {html.escape(Config.CONTACT_EMAIL)}</p>
</td></tr></table></body></html>"""


def send(to, subject, html_body, text_body):
    provider = Config.MAIL_PROVIDER
    if provider == "console":
        log.warning("EMAIL (console mode) to=%s subject=%s\n%s", to, subject, text_body)
        return True
    try:
        if provider == "resend":
            resp = requests.post("https://api.resend.com/emails", timeout=15,
                                 headers={"Authorization": f"Bearer {Config.RESEND_API_KEY}"},
                                 json={"from": Config.MAIL_FROM, "to": [to], "subject": subject,
                                       "html": html_body, "text": text_body})
            if resp.status_code >= 300:
                log.error("resend failed %s: %s", resp.status_code, resp.text[:300])
                return False
            return True
        if provider == "smtp":
            msg = EmailMessage()
            msg["From"], msg["To"], msg["Subject"] = Config.MAIL_FROM, to, subject
            msg.set_content(text_body)
            msg.add_alternative(html_body, subtype="html")
            with smtplib.SMTP(Config.SMTP_HOST, Config.SMTP_PORT, timeout=20) as smtp:
                smtp.starttls()
                if Config.SMTP_USER:
                    smtp.login(Config.SMTP_USER, Config.SMTP_PASSWORD)
                smtp.send_message(msg)
            return True
    except Exception:
        log.exception("email to %s failed", to)
    return False


def send_async(*args):
    threading.Thread(target=send, args=args, daemon=True).start()


def verify_email(to, url):
    title = "Confirm your email"
    intro = f"Thanks for signing up to {Config.BRAND}. Confirm your email to start finding businesses."
    send_async(to, f"Confirm your email for {Config.BRAND}", _layout(title, intro, "Confirm email", url,
               "This link works for 48 hours."), f"{intro}\n\n{url}\n\nThis link works for 48 hours.")


def reset_password(to, url):
    title = "Reset your password"
    intro = "Someone asked to reset the password for this email. If it was you, choose a new one below."
    send_async(to, f"Reset your {Config.BRAND} password", _layout(title, intro, "Choose a new password", url,
               "This link works for 1 hour. If you didn't ask for this, ignore this email."),
               f"{intro}\n\n{url}\n\nThis link works for 1 hour. If you didn't ask for this, ignore this email.")


def invite(to, inviter, workspace_name, url):
    title = f"Join {workspace_name}"
    intro = f"{inviter} invited you to their workspace on {Config.BRAND}, so you can find and message leads together."
    send_async(to, f"{inviter} invited you to {Config.BRAND}", _layout(title, intro, "Accept invite", url,
               "This invite works for 7 days."), f"{intro}\n\n{url}\n\nThis invite works for 7 days.")
