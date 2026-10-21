"""Public website: landing page, pricing, legal pages, plus the app shell."""
from flask import Blueprint, render_template, send_from_directory

from .. import plans
from ..config import Config
from ..security import current_user, current_workspace, login_required

bp = Blueprint("site", __name__)

FAQ = [
    ("Does it send WhatsApp messages for me?",
     "No, and that's on purpose. Each message opens in your own WhatsApp with the text ready, and you press send. "
     "Tools that send automatically from a normal number get it banned. Sending yourself, in business hours, "
     "at a steady pace keeps your number safe."),
    ("Where do the businesses come from?",
     "From Google Maps listings for the type of business and area you choose. You can search a whole city, or pick "
     "an exact spot on the map with a radius and pincode."),
    ("How does it know a website has problems?",
     "It opens each business's website and checks for things an owner would care about: no website at all, only a "
     "Facebook or Justdial page, a broken or parked site, no mobile layout, no HTTPS, an old copyright year, no "
     "WhatsApp button, and more. Pro and Business plans also get Google's mobile speed score."),
    ("Will the messages sound like a bot?",
     "They're written to sound like one person writing to one business: short, polite, and based only on true facts "
     "about that business. Every message is yours to edit before you send it. They can be written in English, Hindi "
     "or Hinglish."),
    ("What counts as a lead?",
     "A new business saved to your list with its website check and a written message. Businesses already in your "
     "list, ones without a phone number, and repeat searches are never counted."),
    ("Can I cancel any time?",
     "Yes. Cancel from Billing and you keep your plan until the end of the period you paid for, then move to Free. "
     "Your leads and history stay in your account."),
    ("Which payment methods do you accept?",
     "UPI Autopay, debit and credit cards, and net banking e-mandates, through Razorpay. Prices are in Indian rupees."),
    ("Is my data shared with other users?",
     "No. Every workspace is private. Other customers never see your searches, leads, messages or replies, even if "
     "they search the same area."),
]


@bp.app_context_processor
def inject():
    user = current_user()
    return {"brand": Config.BRAND, "user": user, "legal": {
        "name": Config.LEGAL_NAME, "email": Config.CONTACT_EMAIL, "address": Config.CONTACT_ADDRESS,
        "grievance": Config.GRIEVANCE_OFFICER or Config.LEGAL_NAME,
    }}


@bp.app_template_filter("inr")
def inr(value):
    """Indian digit grouping: 44990 -> ₹44,990, 125000 -> ₹1,25,000."""
    n = int(round(value or 0))
    s = str(n)
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        s = ",".join(groups) + "," + tail
    return "₹" + s


@bp.get("/")
def home():
    return render_template("site/home.html", plans=[plans.PLANS[k] for k in plans.ORDER],
                           comparison=plans.comparison(), faq=FAQ)


@bp.get("/pricing")
def pricing():
    return render_template("site/pricing.html", plans=[plans.PLANS[k] for k in plans.ORDER],
                           comparison=plans.comparison(), faq=FAQ[4:])


@bp.get("/terms")
def terms():
    return render_template("site/legal/terms.html")


@bp.get("/privacy")
def privacy():
    return render_template("site/legal/privacy.html")


@bp.get("/refunds")
def refunds():
    return render_template("site/legal/refunds.html")


@bp.get("/acceptable-use")
def acceptable_use():
    return render_template("site/legal/acceptable_use.html")


@bp.get("/contact")
def contact():
    return render_template("site/contact.html")


@bp.get("/app")
@login_required
def app_shell():
    ws, role = current_workspace()
    return render_template("app/app.html", workspace=ws, role=role)


@bp.get("/robots.txt")
def robots():
    body = f"User-agent: *\nDisallow: /app\nDisallow: /api/\nDisallow: /admin\nSitemap: {Config.APP_URL}/sitemap.xml\n"
    return body, 200, {"Content-Type": "text/plain"}


@bp.get("/sitemap.xml")
def sitemap():
    pages = ["/", "/pricing", "/terms", "/privacy", "/refunds", "/acceptable-use", "/contact"]
    urls = "".join(f"<url><loc>{Config.APP_URL}{p}</loc></url>" for p in pages)
    xml = f'<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{urls}</urlset>'
    return xml, 200, {"Content-Type": "application/xml"}


@bp.get("/favicon.svg")
def favicon():
    from flask import current_app
    return send_from_directory(current_app.static_folder, "favicon.svg", max_age=86400)
