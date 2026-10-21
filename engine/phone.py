"""Phone normalisation, mobile detection and WhatsApp link building."""
import re
from urllib.parse import quote

import phonenumbers
from phonenumbers import PhoneNumberType


def _parse(digits):
    try:
        return phonenumbers.parse("+" + digits, None)
    except phonenumbers.NumberParseException:
        return None


def normalise(international, national, country_code="91"):
    """Return digits with country code (e.g. 919876543210), or '' if unusable."""
    if international:
        digits = re.sub(r"\D", "", international)
        if len(digits) >= 10:
            return digits
    digits = re.sub(r"\D", "", national or "")
    if not digits:
        return ""
    digits = digits.lstrip("0")
    if digits.startswith(country_code) and len(digits) > 10:
        return digits
    return country_code + digits


def likely_mobile(digits, country_code="91"):
    """True for mobile numbers, False for landlines (rarely on WhatsApp), None if unknown."""
    num = _parse(digits)
    if num is None or not phonenumbers.is_valid_number(num):
        return None
    kind = phonenumbers.number_type(num)
    if kind == PhoneNumberType.MOBILE:
        return True
    if kind == PhoneNumberType.FIXED_LINE:
        return False
    return None


def whatsapp_link(digits, message, style="web"):
    text = quote(message or "", safe="")
    if style == "app":
        return f"whatsapp://send?phone={digits}&text={text}"
    return f"https://wa.me/{digits}?text={text}"
