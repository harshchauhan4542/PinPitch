"""Writes outreach and follow-up messages.

Gemini writes the first message from audit facts only. If Gemini is missing, out of free
quota, or fails, a hand-written template is used instead so the pipeline never stops.

The settings dict carries the workspace profile plus the platform's AI settings:
    _gemini_key, gemini_model, gemini_fallback_models, gemini_delay_seconds,
    _on_ai_call  callback that counts one Gemini call
    _scope       keeps message openings varied within one workspace
"""
import random
import re
import threading
import time

# One platform key is shared by every workspace, so calls are spaced out process-wide.
_turn_lock = threading.Lock()
_last_call = [0.0]
_clients = {}
_no_thinking_level = set()  # models that reject the thinking_level setting


class DraftError(Exception):
    pass


# ---------- helpers ----------

def short_name(name):
    """'Sharma Sweets - Best Sweet Shop | Indore' -> 'Sharma Sweets'."""
    first = re.split(r"\s+[-|–—:]\s+|\s*\|\s*", name or "")[0].strip() or (name or "").strip()
    if first.isupper() and len(first) > 4:  # "VANSH REAL ESTATE" -> "Vansh Real Estate"
        first = " ".join(w if "." in w else w.capitalize() for w in first.split())
    return first


def first_name(full):
    return (full or "").strip().split(" ")[0]


def _clean(text):
    text = text.strip().strip('"').strip("“”").strip()
    text = text.replace("**", "").replace("__", "")
    text = re.sub(r"^(here('| i)s|sure)[^\n]*\n+", "", text, flags=re.I)
    text = re.sub(r"\s*[—–]\s*", ", ", text)  # dashes are the commonest AI tell
    text = text.replace(";", ",")
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n\s*\n+", "\n", text)  # WhatsApp style: one idea per line, no gaps
    return text.strip()


def _signature(settings):
    link = settings.get("portfolio_link", "").strip()
    return "\n\n" + random.choice(LINK_LINES).format(link=link) if link else ""


# ---------- Gemini ----------

def _client(key):
    from google import genai

    if key not in _clients:
        _clients.clear()
        _clients[key] = genai.Client(api_key=key)
    return _clients[key]


def _wait_turn(delay):
    with _turn_lock:
        gap = time.time() - _last_call[0]
        if gap < delay:
            time.sleep(delay - gap)
        _last_call[0] = time.time()


def _models(settings):
    seen, out = set(), []
    for m in [settings.get("gemini_model", "")] + list(settings.get("gemini_fallback_models", [])):
        m = (m or "").strip().removeprefix("models/")
        if m and m not in seen:
            seen.add(m)
            out.append(m)
    return out


def generate(prompt, system, settings):
    """Return (text, model). Tries each model in turn; raises DraftError if all fail."""
    from google.genai import errors, types

    key = settings.get("_gemini_key")
    if not key:
        raise DraftError("AI writing isn't configured on the server.")
    client = _client(key)
    delay = max(0, int(settings.get("gemini_delay_seconds", 6)))
    last = "Gemini did not return a message."

    for model in _models(settings):
        for attempt in range(4):
            _wait_turn(delay)
            # Short messages don't need long reasoning: minimal thinking makes Gemma ~25x faster.
            # Models that don't support the setting are remembered and called without it.
            config = {"system_instruction": system, "temperature": 1.0}
            if model not in _no_thinking_level:
                config["thinking_config"] = types.ThinkingConfig(thinking_level="MINIMAL")
            try:
                resp = client.models.generate_content(
                    model=model, contents=prompt, config=types.GenerateContentConfig(**config),
                )
                if settings.get("_on_ai_call"):
                    settings["_on_ai_call"]()
                text = _clean(resp.text or "")
                if text:
                    return text, model
                last = f"{model} returned an empty reply."
                break
            except errors.APIError as e:
                msg = str(e)
                if e.code == 400 and "thinking" in msg.lower() and model not in _no_thinking_level:
                    _no_thinking_level.add(model)
                    continue
                if e.code == 429:
                    if "PerDay" in msg or "per day" in msg.lower():
                        last = f"{model}: free daily limit used up."
                        break  # try the next model
                    last = f"{model}: too many requests per minute."
                    time.sleep(10 * (attempt + 1))
                    continue
                if e.code in (401, 403) or "API key not valid" in msg or "API_KEY_INVALID" in msg:
                    raise DraftError("The AI provider rejected the platform key.")
                if e.code == 404 or "not found" in msg.lower() or "not supported" in msg.lower():
                    last = f"Model '{model}' is not available."
                    break
                if e.code and e.code >= 500:
                    last = f"{model}: Google server error {e.code}."
                    time.sleep(5 * (attempt + 1))
                    continue
                last = f"{model}: {msg[:200]}"
                break
            except Exception as e:  # network errors and anything unexpected
                last = f"{model}: {e}"
                time.sleep(3)
                continue
    raise DraftError(last)


def list_models(key):
    """Text models this key can use."""
    if not key:
        raise DraftError("No Gemini key yet.")
    names = []
    for m in _client(key).models.list():
        actions = getattr(m, "supported_actions", None) or []
        name = (m.name or "").removeprefix("models/")
        if "generateContent" in actions and "gemini" in name and not any(
            x in name for x in ("image", "tts", "audio", "embedding", "live", "veo", "imagen")
        ):
            names.append(name)
    return sorted(set(names))


# ---------- prompts ----------

SITUATION = {
    "none": "They have NO website. Google Maps shows no website for them.",
    "social": "They have no real website, only a social media or directory page.",
    "broken": "They have a website link on Google, but it is broken or dead.",
    "weak": "They have a website, but it has real problems.",
    "ok": "Their website is basically fine. Offer a small, useful upgrade, not a rebuild.",
}

LANG_RULES = {
    "English": (
        "Write in polite, everyday Indian English, the way a well-mannered young local freelancer types on WhatsApp: "
        "simple words, natural (not textbook) grammar, warm and respectful."
    ),
    "Hinglish": (
        "Write in polite Hinglish: Hindi words in Latin (English) letters mixed with common English words, "
        "the way people text on WhatsApp in India. Use 'aap', never 'tum'. Use gender-neutral first-person phrasing "
        "(avoid verb forms like 'karta/karti hoon'; prefer 'mera kaam ... hai', passive voice)."
    ),
    "Hindi": (
        "Write in polite, conversational Hindi in Devanagari script. Keep common English words like "
        "website, Google, WhatsApp in English. Use 'आप'. Use gender-neutral first-person phrasing "
        "(avoid verb forms like 'करता/करती हूँ'; prefer 'मेरा काम ... है', passive voice)."
    ),
}

SYSTEM = """You write the first WhatsApp message from a local freelance web designer to a small business owner.
Goal: a polite, genuine message that a busy owner actually wants to reply to. It must read like one real person
wrote it for this one business. If it sounds like marketing, a template or AI, it fails.

Always:
- Be respectful and warm. Use "ji", "sir" or "ma'am" only where it sounds natural, not in every line.
- Say who the sender is (first name, makes websites) somewhere in the message.
- Mention exactly ONE concrete thing about THIS business from the facts. If a website problem is given as the
  main fact, mention it plainly and kindly, as something the sender noticed while looking the business up on Google
  (for example "your website link on Google isn't opening"). Never say the sender analysed, audited, scanned,
  checked, reviewed or tested their website, and never mention a report, tool or score.
- Think about what customers of this kind of business want before they visit (menu and timings, photos of past
  work, prices or packages, booking an appointment, class schedule, available properties, directions) and mention
  ONE benefit that truly fits this business type.
- Include the sender's free offer.
- End with ONE easy, low-effort question they can answer with a word, then the polite closing you're given.
  Never use the phrase "won't bother you".

Sound human:
- Plain words, natural rhythm, contractions are fine. At most one exclamation mark.
- Never use: "I came across", "I hope this message finds you well", "I wanted to reach out", "I noticed that",
  "online presence", "digital presence", "elevate", "enhance", "boost", "leverage", "seamless", "game-changer",
  "in today's digital world", "next level", "unlock", "stand out", "I'd love to", "reach a wider audience",
  "showcase", "take a moment". No dashes of any kind, no semicolons. No flattery, no lists.

Facts:
- Use ONLY the facts given. Never invent prices, results, numbers, compliments or details about the business.
- No emojis, hashtags, markdown, asterisks, subject lines or placeholders like [Name].
- Do not include any link; the portfolio link is added separately.
- Keep it short: 45 to 75 words, at most 5 lines. Start a new line for each idea, with no blank lines between.
- Word the customer benefit in a fresh, specific way for this business. Don't reuse stock phrases.
- Never pretend the sender is a customer or was looking for their service. The sender is a web designer.
- Output only the message text."""


# Each message gets a different approach so no two read alike.
APPROACHES = {
    "heads_up": "Open with a friendly, helpful heads-up about the website problem, as one person helping another. "
                "Then offer to fix it.",
    "customer_view": "Open by describing, in the third person, what happens when someone nearby searches Google for "
                     "this kind of business (for example 'When someone in [their area] searches for a gym...'). "
                     "Never say the sender was searching for or needed this service.",
    "question_first": "Open with a simple, genuine question about how their customers usually find them or contact "
                      "them. Then connect it to how a website could help.",
    "offer_first": "Open by greeting them and going straight to the free offer, then give the one reason it would help.",
    "local": "Open by mentioning that the sender is also from the same city and likes helping local businesses.",
    "reviews": "Open by sincerely mentioning that people clearly trust them, using their real Google rating and "
               "review count, then point out the gap.",
    "short": "Keep the whole message to 2 short lines plus the question. Very direct, still polite.",
}

GREETINGS = ["Namaste", "Hello", "Hi", "Namaste ji", "Good morning" , "Hello sir", "Greetings"]
LENGTHS = ["3 short lines", "4 short lines", "3 lines, the middle one a little longer", "2 or 3 lines"]
QUESTIONS = [
    "ask if you can send the free sample",
    "ask if they'd like to see what it could look like",
    "ask if they already have someone handling their website",
    "ask if it's okay to share a quick idea here on WhatsApp",
    "ask if they'd be open to a 5 minute call this week",
    "ask whether a website is something they have thought about",
]
NO_PRESSURE = [
    "say it's completely fine if now isn't the right time",
    "say a simple no is perfectly okay too",
    "thank them for reading and say there's no pressure",
    "say that if they're not interested you won't message again",
    "say they can just ignore this if it's not useful",
]
LINK_LINES = [
    "You can see my work here: {link}",
    "Some of my work: {link}",
    "My portfolio: {link}",
    "Here's my work if you'd like to have a look: {link}",
]

_recent_openings = {}  # per workspace: first lines of recent messages, so the next one starts differently
_openings_lock = threading.Lock()


def _main_fact(lead):
    issues = lead.get("issues") or []
    if not issues:
        return ""
    order = ["does not load", "business.site", "for sale", "certificate", "HTTPS", "mobile", "outdated",
             "slow", "heavy", "free web address", "contact", "WhatsApp", "content", "Google basics", "only", "goes to"]
    for key in order:
        for i in issues:
            if key.lower() in i.lower():
                return i
    return issues[0]


def _pick_approach(lead, same_city):
    t = lead.get("site_type")
    options = []
    if t in ("broken", "weak") and lead.get("issues"):
        options += ["heads_up", "heads_up", "customer_view", "question_first"]
    if t in ("none", "social"):
        options += ["customer_view", "question_first", "offer_first", "short"]
    if t == "ok":
        options += ["question_first", "offer_first", "short"]
    if same_city:
        options += ["local"]
    if (lead.get("reviews") or 0) >= 20 and (lead.get("rating") or 0) >= 4.2:
        options += ["reviews", "reviews"]
    return random.choice(options or list(APPROACHES))


def build_prompt(lead, settings):
    name = short_name(lead.get("name"))
    city = (settings.get("my_city") or "").split(",")[0].strip()
    same_city = bool(city) and city.lower() in (lead.get("address") or "").lower()

    facts = [
        f"Business short name: {name}",
        f"Business type: {lead.get('category') or 'local business'}",
        f"Situation: {SITUATION.get(lead.get('site_type'), SITUATION['weak'])}",
    ]
    main = _main_fact(lead)
    if main:
        facts.append(f"Main fact to mention: {main}")
    if lead.get("speed_score") is not None and lead.get("speed_score") < 50:
        facts.append("Their site is slow to open on phones.")
    if lead.get("rating") and (lead.get("reviews") or 0) >= 20:
        facts.append(f"Google rating: {lead['rating']} stars from {lead['reviews']} reviews")
    if lead.get("address"):
        facts.append(f"Business address: {lead['address']}")

    me = first_name(settings.get("my_name")) or "a web designer"
    sender = [f"Sender first name: {me}"]
    if settings.get("my_city"):
        sender.append(f"Sender is based in: {settings['my_city']}" + (" (same city as the business)" if same_city else ""))
    if settings.get("my_business"):
        sender.append(f"Sender's studio name: {settings['my_business']}")
    sender.append(f"Sender offers: {settings.get('my_services')}")
    if settings.get("offer"):
        sender.append(f"Free offer: {settings['offer']}")
    if settings.get("message_notes"):
        sender.append("The sender wants the message to include (use these true details naturally, briefly, "
                      f"without changing the facts about the business): {settings['message_notes']}")

    approach = _pick_approach(lead, same_city)
    has_site = lead.get("site_type") in ("broken", "weak", "ok")
    questions = [q for q in QUESTIONS if has_site or "handling their website" not in q]
    language = settings.get("language", "English")
    style = [
        f"Approach: {APPROACHES[approach]}",
        f"Length: {random.choice(LENGTHS)}.",
        f"Closing question: {random.choice(questions)}.",
        f"Polite closing: {random.choice(NO_PRESSURE)}, in your own words.",
    ]
    if language == "English":
        style.insert(0, f"Greeting word to use: {random.choice(GREETINGS)}")
    recent = _recent_openings.get(settings.get("_scope"), [])
    if recent:
        style.append("Do NOT start like any of these recent messages: " + " | ".join(recent[-4:]))

    return (
        "\n".join(facts)
        + "\n\n" + "\n".join(sender)
        + "\n\nHow to write this one:\n" + "\n".join(style)
        + f"\n\nLanguage: {LANG_RULES.get(language, LANG_RULES['English'])}"
        + "\nWrite the message now."
    )


def _remember_opening(text, scope=None):
    first = text.strip().split("\n")[0][:70]
    with _openings_lock:
        if len(_recent_openings) > 5000:
            _recent_openings.clear()
        recent = _recent_openings.setdefault(scope, [])
        recent.append(first)
        del recent[:-6]


# ---------- templates (used when Gemini is unavailable) ----------

def _observation_en(lead, name):
    t = lead.get("site_type")
    issues = lead.get("issues") or []
    first = issues[0] if issues else ""
    if t == "none":
        return f"Saw {name} on Google Maps, but there's no website listed for you yet."
    if t == "social":
        m = re.search(r"(?:only|goes to) (.+?)(?:,|$)", first)
        where = m.group(1) if m else "a social media page"
        return f"Saw {name} on Google Maps. Right now there's only {where}, no proper website."
    if t == "broken":
        if "business.site" in first:
            return "I noticed your Google business.site website no longer works. Google shut those sites down in 2024."
        if "for sale" in first:
            return "I tried your website from Google Maps and it shows a 'for sale' or 'coming soon' page."
        return "I tried opening your website from Google Maps but it did not load for me."
    if t == "weak" and len(issues) >= 2:
        return f"I had a look at your website and noticed a couple of things: {issues[0]}, and {issues[1]}."
    if issues:
        return f"I had a look at your website. It covers the basics, one quick win would be fixing this: {first}."
    return "I had a look at your website. It covers the basics, and a few small upgrades could bring more enquiries."


def _notes(s):
    """The user's own "what every message should include" text, as one line (used by templates)."""
    notes = " ".join((s.get("message_notes") or "").split())
    return [notes] if notes else []


def _template_en(lead, s):
    name = short_name(lead.get("name"))
    me = first_name(s.get("my_name")) or "a web designer"
    intro = f"Hello {name}, I'm {me}"
    intro += f" from {s['my_business']}" if s.get("my_business") else ""
    city = (s.get("my_city") or "").split(",")[0].strip()
    if city and city.lower() in (lead.get("address") or "").lower():
        intro += f". I make websites for local businesses here in {city}."
    else:
        intro += ". I make websites for local businesses."
    offer = s.get("offer") or "a free sample homepage"
    help_line = f"I can make you {offer}."
    ask = "Would you like to see it? No problem if not interested, I won't message again."
    return "\n".join([intro, _observation_en(lead, name), help_line] + _notes(s) + [ask]) + _signature(s)


def _template_hinglish(lead, s):
    name = short_name(lead.get("name"))
    me = first_name(s.get("my_name")) or "web designer"
    t = lead.get("site_type")
    issues = lead.get("issues") or []
    obs = {
        "none": f"Google Maps par {name} dekha, abhi aapki koi website nahi hai.",
        "social": f"Google Maps par {name} dekha, abhi sirf social media page hai, proper website nahi.",
        "broken": "Google Maps se aapki website kholne ki koshish ki, par woh khul nahi rahi.",
    }.get(t) or (f"Aapki website dekhi, kuch cheezein improve ho sakti hain, jaise: {', '.join(issues[:2])}."
                 if issues else "Aapki website dekhi, kuch chhote upgrades se zyada enquiries aa sakti hain.")
    lines = [
        f"Namaste {name} team, mera naam {me} hai. Mera kaam local businesses ke liye websites banana hai.",
        obs,
        "Aapke liye ek free homepage sample taiyaar kiya ja sakta hai, paise dene se pehle aap dekh lijiye.",
        *_notes(s),
        "Kya aap dekhna chahenge? Interest na ho toh koi baat nahi, dobara message nahi aayega.",
    ]
    return "\n".join(lines) + _signature(s)


def _template_hindi(lead, s):
    name = short_name(lead.get("name"))
    me = first_name(s.get("my_name")) or "वेब डिज़ाइनर"
    t = lead.get("site_type")
    issues = lead.get("issues") or []
    obs = {
        "none": f"Google Maps पर {name} देखा, अभी आपकी कोई वेबसाइट नहीं है।",
        "social": f"Google Maps पर {name} देखा, अभी सिर्फ़ सोशल मीडिया पेज है, कोई proper वेबसाइट नहीं।",
        "broken": "Google Maps से आपकी वेबसाइट खोलने की कोशिश की, पर वह खुल नहीं रही।",
    }.get(t) or (f"आपकी वेबसाइट देखी, कुछ चीज़ें बेहतर हो सकती हैं, जैसे: {', '.join(issues[:2])}।"
                 if issues else "आपकी वेबसाइट देखी, कुछ छोटे बदलावों से ज़्यादा enquiries आ सकती हैं।")
    lines = [
        f"नमस्ते {name} टीम, मेरा नाम {me} है। मेरा काम लोकल बिज़नेस के लिए वेबसाइट बनाना है।",
        obs,
        "आपके लिए एक फ्री होमपेज सैंपल तैयार किया जा सकता है, पैसे देने से पहले आप देख लीजिए।",
        *_notes(s),
        "क्या आप देखना चाहेंगे? रुचि न हो तो कोई बात नहीं, दोबारा मैसेज नहीं आएगा।",
    ]
    return "\n".join(lines) + _signature(s)


TEMPLATES = {"English": _template_en, "Hinglish": _template_hinglish, "Hindi": _template_hindi}


def template_message(lead, settings):
    return TEMPLATES.get(settings.get("language"), _template_en)(lead, settings)


def followup_message(lead, settings):
    name = short_name(lead.get("name"))
    lang = settings.get("language")
    if lang == "Hinglish":
        return (f"Namaste {name} team, pichhle hafte website ke baare mein message kiya tha. "
                "Agar aap free sample dekhna chahein toh bata dijiye. Interest na ho toh koi baat nahi.")
    if lang == "Hindi":
        return (f"नमस्ते {name} टीम, पिछले हफ़्ते वेबसाइट के बारे में मैसेज किया था। "
                "अगर आप फ्री सैंपल देखना चाहें तो बता दीजिए। रुचि न हो तो कोई बात नहीं।")
    offer = settings.get("offer") or "a free sample homepage"
    return (f"Hi {name} team, just following up on my message from last week. "
            f"Happy to make {offer}. Just reply yes if you'd like it, and no worries if not.")


# ---------- main entry ----------

def draft_message(lead, settings, use_gemini=True):
    """Return (text, source, error). Never raises."""
    if use_gemini and settings.get("_gemini_key"):
        try:
            text, model = generate(build_prompt(lead, settings), SYSTEM, settings)
            _remember_opening(text, settings.get("_scope"))
            return text + _signature(settings), f"ai:{model}", ""
        except DraftError as e:
            return template_message(lead, settings), "template", str(e)
    reason = "" if not use_gemini else "AI writing is off, so a template was used."
    return template_message(lead, settings), "template", reason
