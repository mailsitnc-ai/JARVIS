# Evolved by JARVIS on 2026-09-30 21:00 for: evaluate the number of days until christmas
import re
from datetime import date, datetime

SKILL = {'name': 'days_until_date', 'description': 'Calculate the number of days from today to a specified future date.', 'triggers': ['\\bdays?\\s+until\\b'], 'version': 1, 'origin': 'evolved'}


def _parse_target(request: str) -> date:
    """Return a date object for the requested target.

    Currently understands:
    - "christmas" -> Dec 25 of this year or next year if already passed
    - month day patterns like "July 4", "4 July", "2025-12-31"
    """
    lowered = request.lower()

    # Christmas shortcut
    if "christmas" in lowered:
        today = date.today()
        target = date(today.year, 12, 25)
        if target < today:
            target = date(today.year + 1, 12, 25)
        return target

    # Try ISO date YYYY-MM-DD
    iso_match = re.search(r"\b(\d{4})[-/](\d{1,2})[-/](\d{1,2})\b", request)
    if iso_match:
        y, m, d = map(int, iso_match.groups())
        return date(y, m, d)

    # Try month name + day (e.g., "July 4" or "4 July")
    month_names = {
        "january": 1, "february": 2, "march": 3, "april": 4,
        "may": 5, "june": 6, "july": 7, "august": 8,
        "september": 9, "october": 10, "november": 11, "december": 12
    }
    # month day
    md_match = re.search(r"\b(" + "|".join(month_names) + r")\s+(\d{1,2})\b", lowered)
    if md_match:
        month = month_names[md_match.group(1)]
        day = int(md_match.group(2))
        year = date.today().year
        target = date(year, month, day)
        if target < date.today():
            target = date(year + 1, month, day)
        return target

    # day month
    dm_match = re.search(r"\b(\d{1,2})\s+(" + "|".join(month_names) + r")\b", lowered)
    if dm_match:
        day = int(dm_match.group(1))
        month = month_names[dm_match.group(2)]
        year = date.today().year
        target = date(year, month, day)
        if target < date.today():
            target = date(year + 1, month, day)
        return target

    # Fallback: assume next year same month/day as today (no specific target)
    raise ValueError("Could not determine target date.")


def run(request: str, context: dict) -> str:
    try:
        target_date = _parse_target(request)
    except ValueError:
        return "I couldn't understand which date you mean. Please specify a date like 'Christmas' or 'July 4'."

    today = date.today()
    delta = (target_date - today).days
    if delta < 0:
        # Should not happen because _parse_target ensures future date
        return "The date you asked for is in the past."
    return f"There are {delta} day{'s' if delta != 1 else ''} until {target_date.strftime('%B %d, %Y')}."
