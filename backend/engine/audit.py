"""Website audit: turns a business's website into a short list of true, checkable facts.

site_type is one of:
  none    no website on Google Maps
  social  only a Facebook / Instagram / Linktree / directory page
  broken  website does not load, is parked, or is a dead Google business.site page
  weak    2 or more issues found
  ok      looks fine (0 or 1 issue)

"issues" are plain-English facts a shop owner understands; they can go into messages.
"tech_notes" are for you only (platform, old code) to help you plan the pitch.
"""
import ipaddress
import re
import socket
import time
import warnings
from datetime import datetime
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

warnings.filterwarnings("ignore", message="Unverified HTTPS request")

MAX_BYTES = 3_000_000
MAX_REDIRECTS = 5
BLOCKED_HOSTS = {"localhost", "metadata", "metadata.google.internal", "metadata.goog"}


class UnsafeURL(requests.RequestException):
    """The website points somewhere a server must never fetch (private network, cloud metadata)."""


def _check_host(url):
    parts = urlparse(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise UnsafeURL("unsupported address")
    host = parts.hostname.lower().rstrip(".")
    if host in BLOCKED_HOSTS or host.endswith((".internal", ".local", ".localhost")):
        raise UnsafeURL("private address")
    try:
        infos = socket.getaddrinfo(host, parts.port or (443 if parts.scheme == "https" else 80), proto=socket.IPPROTO_TCP)
    except socket.gaierror as e:
        raise requests.ConnectionError(f"could not resolve {host}") from e
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast
                or ip.is_unspecified or not ip.is_global):
            raise UnsafeURL("private address")


def safe_get(url, verify=True, timeout=12):
    """GET that refuses private-network targets at every redirect hop and stops reading after MAX_BYTES."""
    session = requests.Session()
    for _ in range(MAX_REDIRECTS + 1):
        _check_host(url)
        resp = session.get(url, headers=HEADERS, timeout=timeout, allow_redirects=False, verify=verify, stream=True)
        if resp.is_redirect or resp.status_code in (301, 302, 303, 307, 308):
            location = resp.headers.get("Location")
            resp.close()
            if not location:
                break
            url = urljoin(url, location)
            continue
        body = bytearray()
        for chunk in resp.iter_content(65536):
            body.extend(chunk)
            if len(body) >= MAX_BYTES:
                break
        resp.close()
        resp._content = bytes(body)
        resp._content_consumed = True
        return resp
    raise requests.TooManyRedirects("too many redirects")

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/130.0 Safari/537.36"
    ),
    "Accept-Language": "en-IN,en;q=0.9",
}

SOCIAL_DOMAINS = {
    "facebook.com": "a Facebook page",
    "fb.com": "a Facebook page",
    "instagram.com": "an Instagram page",
    "linktr.ee": "a Linktree page",
    "wa.me": "a WhatsApp link",
    "api.whatsapp.com": "a WhatsApp link",
    "whatsapp.com": "a WhatsApp link",
    "youtube.com": "a YouTube channel",
    "x.com": "an X (Twitter) page",
    "twitter.com": "an X (Twitter) page",
    "linkedin.com": "a LinkedIn page",
    "justdial.com": "a Justdial listing",
    "indiamart.com": "an IndiaMART listing",
    "sulekha.com": "a Sulekha listing",
    "zomato.com": "a Zomato listing",
    "swiggy.com": "a Swiggy listing",
    "practo.com": "a Practo listing",
    "magicpin.in": "a magicpin listing",
    "g.page": "only their Google profile",
    "maps.app.goo.gl": "only their Google profile",
    "goo.gl": "only their Google profile",
    "bit.ly": "a short link",
}

FREE_SUBDOMAINS = (
    "wixsite.com", "blogspot.com", "weebly.com", "godaddysites.com", "wordpress.com",
    "webnode.page", "site123.me", "jimdosite.com", "business.site", "mystrikingly.com",
    "netlify.app", "vercel.app", "github.io", "sites.google.com", "dukaan.app", "mydukaan.io",
)

PARKED_PHRASES = (
    "domain is for sale", "this domain may be for sale", "buy this domain", "domain for sale",
    "parked free", "parkingcrew", "sedoparking", "this domain has expired", "domain has been registered",
    "website coming soon", "under construction", "account suspended", "this account has been suspended",
)

PLATFORMS = (
    ("Wix", ("wixstatic.com", "wix.com", "_wixcssimports")),
    ("WordPress", ("wp-content", "wp-includes")),
    ("Shopify", ("cdn.shopify.com",)),
    ("Squarespace", ("squarespace.com", "static1.squarespace")),
    ("GoDaddy builder", ("img1.wsimg.com", "godaddysites")),
    ("Webflow", ("webflow.com", "website-files.com")),
    ("Blogger", ("blogger.com/static", "blogblog.com", "blogspot.com")),
    ("Google Sites", ("sites.google.com",)),
    ("Weebly", ("weebly.com", "editmysite.com")),
    ("Dukaan", ("mydukaan", "dukaan.app")),
)


def _domain(url):
    host = urlparse(url if "://" in url else "http://" + url).netloc.lower()
    host = host.split(":")[0]
    return host[4:] if host.startswith("www.") else host


def _matches(host, domain):
    return host == domain or host.endswith("." + domain)


def has_own_website(url):
    """True if the listing links to a real website of the business's own. A Facebook / Instagram /
    Linktree / directory page, or a shut-down Google business.site page, doesn't count."""
    url = (url or "").strip()
    if not url:
        return False
    host = _domain(url)
    if not host:
        return False
    return not any(_matches(host, d) for d in SOCIAL_DOMAINS) and not _matches(host, "business.site")


def audit(url):
    result = {
        "site_type": "none", "issues": [], "tech_notes": [], "platform": "",
        "final_url": "", "load_ms": None, "needs_check": False,
    }
    url = (url or "").strip()
    if not url:
        return result

    host = _domain(url)
    for domain, label in SOCIAL_DOMAINS.items():
        if _matches(host, domain):
            result["site_type"] = "social"
            result["issues"].append(f"no proper website, only {label}")
            return result

    if _matches(host, "business.site"):
        result["site_type"] = "broken"
        result["issues"].append("their Google business.site website was shut down by Google in 2024")
        return result

    if not url.startswith(("http://", "https://")):
        url = "http://" + url

    ssl_problem = False
    started = time.time()
    blocked = False
    try:
        resp = safe_get(url)
    except UnsafeURL:
        resp, blocked = None, True
    except requests.exceptions.SSLError:
        ssl_problem = True
        # The broken certificate is itself the finding. We re-read the public page only to
        # finish the audit; nothing is sent, so skipping verification here is safe.
        try:
            resp = safe_get(url, verify=False)
        except requests.RequestException:
            resp = None
    except requests.RequestException:
        resp = None
    elapsed = time.time() - started

    if resp is None or resp.status_code >= 400:
        result["site_type"] = "broken"
        code = f" (error {resp.status_code})" if resp is not None else ""
        result["issues"].append("website does not load")
        if blocked:
            result["tech_notes"].append("The website link points to a private address, so it wasn't opened. Check it yourself.")
        else:
            result["tech_notes"].append(f"Request failed{code}. Some sites block scripts: open it yourself before mentioning this.")
        result["needs_check"] = True
        return result

    final = resp.url
    final_host = _domain(final)
    result["final_url"] = final
    result["load_ms"] = int(elapsed * 1000)

    if _matches(final_host, "business.site"):
        result["site_type"] = "broken"
        result["issues"].append("their Google business.site website was shut down by Google in 2024")
        return result

    for domain, label in SOCIAL_DOMAINS.items():
        if _matches(final_host, domain):
            result["site_type"] = "social"
            result["issues"].append(f"the website link goes to {label}, not a real website")
            return result

    html = resp.text or ""
    lower = html.lower()
    soup = BeautifulSoup(html, "html.parser")
    text = soup.get_text(" ", strip=True)

    if any(p in lower for p in PARKED_PHRASES) and len(text) < 3000:
        result["site_type"] = "broken"
        result["issues"].append("the website shows a 'for sale', 'suspended' or 'coming soon' page")
        result["needs_check"] = True
        return result

    issues, notes = result["issues"], result["tech_notes"]

    if ssl_problem:
        issues.append("security certificate error (browsers show a 'not secure' warning)")
    elif final.startswith("http://"):
        issues.append("no HTTPS (browsers mark it 'not secure')")

    if not soup.find("meta", attrs={"name": re.compile("^viewport$", re.I)}):
        issues.append("not mobile friendly (no mobile layout)")

    years = [int(y) for y in re.findall(r"(?:©|&copy;|copyright)\s*(?:\d{4}\s*[-–]\s*)?((?:19|20)\d{2})", html, re.I)]
    this_year = datetime.now().year
    if years:
        latest = max(y for y in years if y <= this_year) if any(y <= this_year for y in years) else None
        if latest and this_year - latest >= 3:
            issues.append(f"looks outdated (copyright {latest})")

    has_tel = soup.find("a", href=re.compile(r"^(tel|mailto):", re.I)) is not None
    has_form = any(
        f.find("textarea") or f.find("input", attrs={"type": re.compile("^(email|tel)$", re.I)})
        for f in soup.find_all("form")
    )
    has_contact_page = any(
        "contact" in (a.get("href") or "").lower() or "contact" in a.get_text(" ", strip=True).lower()
        for a in soup.find_all("a")
    )
    if not has_tel and not has_form and not has_contact_page:
        issues.append("no easy way to call or contact from the site")

    if not re.search(r"wa\.me/|api\.whatsapp\.com|whatsapp://|web\.whatsapp\.com", lower):
        issues.append("no WhatsApp button")

    title = soup.title.string.strip() if soup.title and soup.title.string else ""
    desc = soup.find("meta", attrs={"name": re.compile("^description$", re.I)})
    if not title or not (desc and desc.get("content", "").strip()):
        issues.append("weak Google basics (missing page title or description)")

    if elapsed > 4:
        issues.append(f"slow to load ({elapsed:.1f} seconds)")
    elif len(resp.content) > 1_500_000:
        issues.append("very heavy page (slow on mobile data)")

    if len(text) < 150 and not soup.find("iframe"):
        issues.append("almost no content on the page")

    for free in FREE_SUBDOMAINS:
        if _matches(final_host, free):
            issues.append(f"uses a free web address ({final_host}) instead of its own domain")
            break

    generator = soup.find("meta", attrs={"name": re.compile("^generator$", re.I)})
    assets = " ".join(
        [final_host, (generator.get("content", "") if generator else "")]
        + [t.get("src") or "" for t in soup.find_all(["script", "img"])]
        + [t.get("href") or "" for t in soup.find_all("link") if "alternate" not in (t.get("rel") or [])]
    ).lower()
    if "_wixcssimports" in lower:
        assets += " wix.com"
    for name, markers in PLATFORMS:
        if name.lower() in assets or any(m in assets for m in markers):
            result["platform"] = name
            notes.append(f"Built with {name}")
            break

    jq = re.search(r"jquery[.-]?(1\.[0-8])(?:\.\d+)?(?:\.min)?\.js", lower)
    if jq:
        notes.append(f"Uses very old jQuery {jq.group(1)}")
    if ".swf" in lower or "shockwave-flash" in lower:
        notes.append("Uses Flash, which no browser supports any more")
    if len(soup.find_all("table")) >= 4 and not soup.find(["header", "nav", "section"]):
        notes.append("Table-based layout (built 2005-2012 style)")
    if not soup.find("link", rel=re.compile("icon", re.I)):
        notes.append("No favicon")
    if not soup.find("meta", attrs={"property": "og:image"}):
        notes.append("No preview image when shared on WhatsApp")

    result["site_type"] = "weak" if len(issues) >= 2 else "ok"
    return result
