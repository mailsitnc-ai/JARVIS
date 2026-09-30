"""How much water you've had today - and the first skill that is also a little app.

It exists mostly as the worked example of two things JARVIS gained together: `context["store"]`, so a skill
can keep a number between runs, and `skills/pages/<name>.html`, so a skill can have a screen. Ask it in
words ("how much water have I had") and it answers in words; run `jarvis page water_tracker` and you get
the glasses, reading and writing the same store.

Nothing here is clever, on purpose. It is the shape a forged skill should copy.
"""
import re
import time

SKILL = {
    "name": "water_tracker",
    "description": "Keep track of glasses of water drunk today - 'I had a glass of water', "
                   "'how much water have I had', 'reset my water'. Has its own page: "
                   "jarvis page water_tracker.",
    "triggers": [
        r"\b(?:had|drank|drunk|finished)\b[^.\n]*\bwater\b",
        r"\bglass(?:es)?\s+of\s+water\b",
        r"\bhow\s+much\s+water\b",
        r"\bwater\s+(?:intake|count|tracker|today)\b",
        r"\breset\b[^.\n]*\bwater\b",
    ],
    "version": 1,
    "origin": "builtin",
}

TARGET = 8
_RESET = re.compile(r"\b(?:reset|clear|start\s+over|forget)\b", re.IGNORECASE)
_ASKING = re.compile(r"\bhow\s+much\b|\bhow\s+many\b|\bintake\b|\bcount\b|\btracker\b", re.IGNORECASE)
_HOW_MANY = re.compile(r"\b(\d{1,2})\s+(?:more\s+)?glass", re.IGNORECASE)
_WORDS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6}


def today():
    return time.strftime("%Y-%m-%d")


def count(store):
    """Glasses so far today. A new day starts at nothing rather than inheriting yesterday's."""
    kept = store.all()
    return int(kept.get("cups") or 0) if kept.get("day") == today() else 0


def how_many(request):
    found = _HOW_MANY.search(request)
    if found:
        return max(1, min(20, int(found.group(1))))
    for word, number in _WORDS.items():
        if re.search(rf"\b{word}\s+(?:more\s+)?glass", request, re.IGNORECASE):
            return number
    return 1


def say(cups):
    left = TARGET - cups
    if cups == 0:
        return "None yet today, sir."
    where = f"{cups} glass{'es' if cups != 1 else ''} today"
    if left > 0:
        return f"{where} - {left} to go."
    return f"{where}. That's the day done."


def run(request, context):
    store = context.get("store")
    if store is None:
        return "I've nowhere to keep that, sir - my store isn't available."

    if _RESET.search(request):
        if context.get("dry_run"):
            return "Would set today's water back to nothing."
        store.clear()
        return "Back to nothing, sir."

    if _ASKING.search(request):
        return say(count(store)) + "  (See it: jarvis page water_tracker)"

    added = how_many(request)
    if context.get("dry_run"):
        return f"Would add {added} glass(es) of water to today's count."
    cups = count(store) + added
    store.write({"day": today(), "cups": cups})
    return say(cups)
