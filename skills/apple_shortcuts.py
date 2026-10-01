"""Run anything you have built in Shortcuts - which is how JARVIS reaches the rest of the Apple world.

  'run my good morning shortcut'    'what shortcuts do I have'

HomeKit, Find My, Focus modes, Wallet passes, anything with no AppleScript of its own: if you can wrap
it in a Shortcut, JARVIS can run it by name. Names are matched loosely, because nobody says them exactly.
"""
import re

SKILL = {
    "name": "apple_shortcuts",
    "description": "Run one of your Apple Shortcuts by name - 'run my good morning shortcut' - or list "
                   "them with 'what shortcuts do I have'. This is how JARVIS reaches HomeKit, Find My "
                   "and anything else you can wrap in a Shortcut.",
    "triggers": [
        r"\brun\b[^.]{0,40}\bshortcut\b",
        r"\bshortcut\s+(?:called|named)\b",
        r"\b(?:what|which|list|show)\b[^.]{0,20}\bshortcuts?\b",
        r"\bmy\s+shortcuts?\b",
    ],
    "version": 1,
    "origin": "builtin",
}

_LISTING = re.compile(r"\b(?:what|which|list|show)\b", re.IGNORECASE)
_NAME = re.compile(r"\brun\s+(?:my\s+|the\s+)?(.+?)\s*(?:shortcut)?\s*$", re.IGNORECASE)


def wanted_name(request):
    found = _NAME.search(request.strip())
    if not found:
        return ""
    return re.sub(r"\bshortcut\b", " ", found.group(1), flags=re.IGNORECASE).strip(" .\"'")


def run(request, context):
    from core import apple

    actions = context.get("actions")
    if actions is None:
        return None
    names = apple.shortcut_names()

    if _LISTING.search(request) and not re.search(r"\brun\b", request, re.IGNORECASE):
        if not names:
            return ("You haven't made any Shortcuts yet, sir. Anything you build in the Shortcuts app - "
                    "a HomeKit scene, a Focus, a morning routine - I can then run by name.")
        return f"You have {len(names)}:\n" + "\n".join(f"- {n}" for n in names[:25])

    asked = wanted_name(request)
    if not asked:
        return "Which one, sir? e.g. 'run my good morning shortcut'."
    if not names:
        return ("You have no Shortcuts on this Mac yet, sir - build one in the Shortcuts app and I'll "
                "run it by name.")
    match = apple.match_shortcut(asked)
    if not match:
        return (f"No Shortcut here sounds like “{asked}”. You have: "
                + ", ".join(names[:10]) + ".")
    return actions.run_shortcut(match)
