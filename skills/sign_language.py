"""Fingerspelling as its own thing, not a corner of hand control.

"start sign language", "read my signing", "fingerspell in BSL". The camera watches for letters and
the pointer is left alone - somebody spelling to their computer is not somebody who also wants their
cursor chasing their hand around the screen.

One-handed alphabets (ASL) and two-handed ones (BSL) both work; which alphabet is used can be said
in the request or set once with `jarvis config --set gestures.alphabet=bsl`.
"""
import re

from core import signs

SKILL = {
    "name": "sign_language",
    "description": "Read fingerspelling from the camera and run what you spell - 'start sign "
                   "language', 'fingerspell in BSL', 'stop signing'. One-handed (ASL) and "
                   "two-handed (BSL) alphabets. Separate from hand control: the pointer is not "
                   "touched.",
    "triggers": [
        r"\b(?:sign\s+language|finger\s*spell(?:ing)?|manual\s+alphabet)\b",
        r"\b(?:read|watch)\b[^.\n]*\bmy\s+sign(?:ing|s)?\b",
        r"\b(?:start|stop|turn\s+o(?:n|ff))\b[^.\n]*\bsign(?:ing)?\b",
        r"\bwhat\s+alphabets?\b",
    ],
    "version": 1,
    "origin": "builtin",
}

_OFF = re.compile(r"\b(?:stop|off|end|quit|disable|turn\s+off)\b", re.IGNORECASE)
_WHICH = re.compile(r"\bwhat\s+alphabets?\b|\bwhich\s+alphabets?\b", re.IGNORECASE)


def wanted_alphabet(request: str) -> str:
    """The alphabet named in the request, if one is ('' for whatever is configured)."""
    for name in signs.Alphabet.available():
        if re.search(rf"\b{re.escape(name)}\b", str(request or ""), re.IGNORECASE):
            return name
    return ""


def alphabets() -> str:
    lines = []
    for name in signs.Alphabet.available():
        book = signs.Alphabet.load(name)
        hands = "one hand" if book.hands < 2 else "two hands"
        lines.append(f"  - {name}: {book.language}, {hands}, {len(book.letters)} letters described")
    return "Alphabets I can read:\n" + "\n".join(lines) if lines else "I have no alphabets installed."


def run(request, context):
    if _WHICH.search(request):
        return alphabets()

    from core import gestures

    if _OFF.search(request):
        if context.get("dry_run"):
            return "Would stop reading fingerspelling."
        return gestures.command("sign off")

    if context.get("dry_run"):
        return "Would watch the camera for fingerspelling."
    return gestures.start_signing(context.get("run") or (lambda cmd: None),
                                  context.get("emit"), alphabet=wanted_alphabet(request))
