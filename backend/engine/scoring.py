"""Lead priority 0-100: how much they need you, and how real and active the business is."""
import math

NEED = {"none": 45, "broken": 45, "social": 40, "weak": 30, "ok": 5}


def priority(site_type, reviews, rating, likely_mobile, issue_count=0):
    score = NEED.get(site_type, 10)
    if site_type == "weak":
        score += min(issue_count, 5) * 2
    reviews = reviews or 0
    # Many reviews = busy business that can afford a website. Caps at about 500 reviews.
    score += min(30, round(math.log10(reviews + 1) * 11))
    if rating and rating >= 4.2:
        score += 10
    elif rating and rating >= 3.8:
        score += 5
    if likely_mobile is False:
        score -= 20  # landline: probably not on WhatsApp
    return max(0, min(100, score))


def label(score):
    if score >= 65:
        return "High"
    if score >= 40:
        return "Medium"
    return "Low"
