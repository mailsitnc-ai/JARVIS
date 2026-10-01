"""Your actual calendar - the one on your phone, not a copy of it.

  'what's on today'   'what's on this week'   'am I free tomorrow'
  'put lunch with Maa in my calendar at 1pm tomorrow'

Reads and writes Apple Calendar through core/apple.py, so an event JARVIS adds is on your iPhone before
you have put the laptop down. The first time it asks, macOS will want to allow JARVIS to control
Calendar - that is one dialog, once.
"""
import datetime as dt
import re

SKILL = {
    "name": "apple_calendar",
    "description": "Your Apple Calendar - 'what's on today', 'what's on this week', 'am I free "
                   "tomorrow', 'put lunch with Maa in my calendar at 1pm tomorrow'.",
    "triggers": [
        r"\bwhat(?:'?s| is)\s+(?:on|up|happening)\b[^.]{0,20}\b(?:today|tomorrow|this\s+week|week)\b",
        r"\bmy\s+(?:calendar|schedule|diary|agenda\s+for)\b",
        r"\b(?:what(?:'?s| is)\s+)?(?:on|in)\s+my\s+(?:calendar|diary|schedule)\b",
        r"\bam\s+i\s+free\b",
        r"\b(?:put|add|book|schedule)\b[^.]{0,40}\b(?:calendar|diary)\b",
        r"\bany\s+(?:meetings|events|appointments)\b",
    ],
    "version": 1,
    "origin": "builtin",
}

_ADDING = re.compile(r"\b(?:put|add|book|schedule|create)\b", re.IGNORECASE)
_WEEK = re.compile(r"\bweek\b", re.IGNORECASE)
_TOMORROW = re.compile(r"\btomorrow\b", re.IGNORECASE)


def _when(request, now):
    """The clock time asked for, as a datetime. None when there isn't one."""
    found = re.search(r"\b(?:at\s+)?(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b", request, re.IGNORECASE)
    if not found:
        found = re.search(r"\bat\s+(\d{1,2})(?::(\d{2}))?\b", request, re.IGNORECASE)
        if not found:
            return None
        hour, minute, ampm = int(found.group(1)), int(found.group(2) or 0), ""
    else:
        hour, minute, ampm = int(found.group(1)), int(found.group(2) or 0), found.group(3).lower()
    if ampm == "pm" and hour < 12:
        hour += 12
    elif ampm == "am" and hour == 12:
        hour = 0
    day = now.date() + dt.timedelta(days=1 if _TOMORROW.search(request) else 0)
    when = dt.datetime.combine(day, dt.time(hour % 24, minute))
    if when < now and not _TOMORROW.search(request):
        when += dt.timedelta(days=1)          # "at 9" after 9 means tomorrow morning
    return when


def _title(request):
    body = re.sub(r"\b(?:put|add|book|schedule|create)\b", " ", request, flags=re.IGNORECASE)
    body = re.sub(r"\b(?:in|on|to)\s+(?:my\s+)?(?:calendar|diary|schedule)\b", " ", body, flags=re.IGNORECASE)
    body = re.sub(r"\bat\s+\d{1,2}(?::\d{2})?\s*(?:am|pm)?\b", " ", body, flags=re.IGNORECASE)
    body = re.sub(r"\b(?:today|tomorrow|please)\b", " ", body, flags=re.IGNORECASE)
    return " ".join(body.split()).strip(" .,")


def run(request, context):
    actions = context.get("actions")
    if actions is None:
        return None
    now = dt.datetime.now()

    if _ADDING.search(request):
        when = _when(request, now)
        title = _title(request)
        if when is None:
            return "What time, sir? e.g. 'put lunch with Maa in my calendar at 1pm tomorrow'."
        if not title:
            return "What should I call it, sir?"
        return actions.apple_event(title, when)

    days = 7 if _WEEK.search(request) else (2 if _TOMORROW.search(request) else 1)
    events = actions.apple_events(days)
    if isinstance(events, list) and events and isinstance(events[0], dict) and events[0].get("error"):
        return events[0]["error"]
    span = "this week" if days == 7 else ("tomorrow" if days == 2 else "today")
    if not events:
        return f"Nothing in your calendar {span}, sir."
    lines = [f"- {e['when']}  {e['what']}" + (f"  ({e['calendar']})" if e.get("calendar") else "")
             for e in events[:12]]
    return f"{len(events)} thing(s) {span}:\n" + "\n".join(lines)
