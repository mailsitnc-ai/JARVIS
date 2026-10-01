"""Text someone on iMessage, or ring them - the two things Siri is asked for most.

  'imessage Inaya saying running late'    'text +919876543210 that I'm on my way'
  'call Maa'                              'ring +919876543210'

Messages goes out through the Mac's own Messages app, so it is a blue bubble from your number, not a
third-party bridge. A call is handed to your iPhone over Continuity, exactly as Siri does it.

Both ask first, every time, autonomy or not: a message you did not mean to send cannot be unsent, and a
phone that rings someone at 2am is not a thing to be casual about.
"""
import re

SKILL = {
    "name": "imessage",
    "description": "Send an iMessage or place a call through your iPhone - 'imessage Inaya saying "
                   "running late', 'text +919876543210 that I'm on my way', 'call Maa'. Asks before "
                   "sending or ringing.",
    "triggers": [
        r"\bi-?message\b",
        r"\btext\s+(?:to\s+)?[\w+][\w +\-]{0,30}?\s+(?:saying|that|about)\b",
        r"\bsend\b[^.]{0,30}\b(?:on|over|via)\s+i-?message\b",
        r"^\W*(?:please\s+)?(?:call|ring|phone|dial)\s+(?:up\s+)?[\w+][\w +\-]{0,30}$",
        r"\b(?:call|ring|phone|dial)\s+(?:up\s+)?[\w+][\w +\-]{0,30}\s+(?:for\s+me|now|please)\b",
    ],
    "version": 1,
    "origin": "builtin",
}

_CALLING = re.compile(r"^\W*(?:please\s+)?(?:call|ring|phone|dial)\s+(?:up\s+)?(?P<who>[\w+][\w +\-]{0,30}?)"
                      r"(?:\s+(?:for\s+me|now|please))?\s*$", re.IGNORECASE)
_TEXTING = re.compile(r"\b(?:i-?message|text|message|send)\s+(?:to\s+)?(?P<who>[\w+][\w +\-]{0,30}?)\s+"
                      r"(?:saying|that|about|:)\s+(?P<body>.+)$", re.IGNORECASE | re.DOTALL)
_A_NUMBER = re.compile(r"^[+\d][\d\s\-()]{4,}$")


def _handle(who, context):
    """Turn what he said into something Messages or the phone can dial. ("", reason) when it can't."""
    from core import apple

    asked = " ".join(str(who or "").split()).strip(" .,")
    if not asked:
        return "", "Who, sir?"
    if _A_NUMBER.match(asked):
        return re.sub(r"[^\d+]", "", asked), ""
    found, number = apple.lookup_contact(asked)
    if not found:
        return "", (f"“{asked}” isn't in your Contacts, sir. Give me the number and I'll use "
                    f"that, or add them to Contacts and I'll remember them for good.")
    if not number:
        return "", f"{found} is in your Contacts but has no number on the card, sir."
    return number, ""


def run(request, context):
    actions = context.get("actions")
    if actions is None:
        return None

    calling = _CALLING.match(request.strip())
    if calling:
        number, trouble = _handle(calling.group("who"), context)
        if trouble:
            return trouble
        if context.get("dry_run"):
            return f"Would ring {number}."
        return actions.place_call(number)

    texting = _TEXTING.search(request)
    if not texting:
        return None          # a trigger caught it loosely; let the other messaging skills have it
    body = " ".join(texting.group("body").split()).strip(" .\"'")
    if not body:
        return "What should the message say, sir?"
    number, trouble = _handle(texting.group("who"), context)
    if trouble:
        return trouble
    if context.get("dry_run"):
        return f"Would send “{body[:60]}” to {number} on iMessage."
    return actions.imessage(number, body)
