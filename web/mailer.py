"""Account emails: confirm email, welcome, password reset, password changed.

MAIL_PROVIDER=smtp     any SMTP server (Gmail with an app password, Zoho, Brevo...)
MAIL_PROVIDER=resend   Resend HTTP API (needs your own domain)
MAIL_PROVIDER=console  print to the log (tests, or local runs without email settings)

Emails are sent during the request, not in a background thread: Cloud Run pauses the CPU once a
response is returned, which would leave background emails unsent.
"""
import html as htmllib
import logging
import re
import smtplib
from email.message import EmailMessage
from email.utils import formataddr, make_msgid, parseaddr
from urllib.parse import urlparse

import requests
from flask import render_template

from . import plans
from .config import Config

log = logging.getLogger("mail")


def _context(user, **extra):
    return {
        "brand": Config.BRAND, "app_url": Config.APP_URL, "app_host": urlparse(Config.APP_URL).netloc,
        "contact": Config.CONTACT_EMAIL, "name": (user.name or "").split(" ")[0] or "there", "email": user.email,
        "free_leads": plans.get("free").leads, "button_url": "", "button_text": "", **extra,
    }


def _text_version(html):
    """Readable plain-text copy of the HTML email (for clients that don't show HTML, and spam filters)."""
    text = re.sub(r"(?is)<(style|title|head)[^>]*>.*?</\1>", "", html)
    text = re.sub(r'(?is)<a [^>]*href="([^"]+)"[^>]*>(.*?)</a>', lambda m: f"{m.group(2)} ({m.group(1)})"
                  if m.group(1) not in m.group(2) and not m.group(1).startswith("mailto:") else m.group(2), text)
    text = re.sub(r"(?i)<br\s*/?>|</(p|tr|h1|div)>", "\n", text)
    text = re.sub(r"<[^>]+>", "", text)
    text = re.sub(r"[ \t]+", " ", text)
    text = "\n".join(line.strip() for line in text.splitlines())
    return htmllib.unescape(re.sub(r"\n{3,}", "\n\n", text).strip())


def send(to, subject, html, text):
    """Send one email. Returns True on success; failures are logged, never raised."""
    provider = Config.MAIL_PROVIDER
    if provider == "console":
        log.warning("EMAIL (console mode, not sent) to=%s subject=%s\n%s", to, subject, text)
        return True
    try:
        if provider == "resend":
            resp = requests.post("https://api.resend.com/emails", timeout=15,
                                 headers={"Authorization": f"Bearer {Config.RESEND_API_KEY}"},
                                 json={"from": Config.MAIL_FROM, "to": [to], "subject": subject, "html": html,
                                       "text": text, "reply_to": Config.CONTACT_EMAIL})
            if resp.status_code >= 300:
                log.error("resend failed %s: %s", resp.status_code, resp.text[:300])
                return False
        elif provider == "smtp":
            name, addr = parseaddr(Config.MAIL_FROM)
            msg = EmailMessage()
            msg["From"] = formataddr((name or Config.BRAND, addr or Config.SMTP_USER))
            msg["To"] = to
            msg["Subject"] = subject
            msg["Reply-To"] = Config.CONTACT_EMAIL
            msg["Message-ID"] = make_msgid(domain=(addr or Config.SMTP_USER).split("@")[-1])
            msg.set_content(text)
            msg.add_alternative(html, subtype="html")
            with smtplib.SMTP(Config.SMTP_HOST, Config.SMTP_PORT, timeout=20) as smtp:
                smtp.starttls()
                if Config.SMTP_USER:
                    smtp.login(Config.SMTP_USER, Config.SMTP_PASSWORD.replace(" ", ""))
                smtp.send_message(msg)
        else:
            log.error("unknown MAIL_PROVIDER %r", provider)
            return False
        log.info("email sent to=%s subject=%s", to, subject)
        return True
    except Exception:
        log.exception("email to %s failed", to)
        return False


def _send_template(user, template, subject, **extra):
    ctx = _context(user, subject=subject, **extra)
    html = render_template(f"email/{template}.html", **ctx)
    return send(user.email, subject, html, _text_version(html))


def verify_email(user, url):
    return _send_template(user, "verify", f"Confirm your email for {Config.BRAND}",
                          heading="Confirm your email", preheader="One click and you're ready to find your first leads.",
                          button_url=url, button_text="Confirm my email")


def welcome(user):
    return _send_template(user, "welcome", f"You're all set on {Config.BRAND}",
                          heading="You're all set", preheader="Three steps to your first reply.",
                          button_url=f"{Config.APP_URL}/app#welcome", button_text=f"Open {Config.BRAND}")


def reset_password(user, url):
    return _send_template(user, "reset", f"Reset your {Config.BRAND} password",
                          heading="Reset your password", preheader="This link works for 1 hour.",
                          button_url=url, button_text="Choose a new password")


def password_changed(user):
    return _send_template(user, "password_changed", f"Your {Config.BRAND} password was changed",
                          heading="Your password was changed", preheader="If this wasn't you, reset it now.",
                          button_url=f"{Config.APP_URL}/forgot", button_text="Reset my password")
