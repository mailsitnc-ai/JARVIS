"""Ask JARVIS what you were doing, or what it has done for you.

"where was I", "what was I doing", "what did you do today", "pick up where we left off". Answered
from the journal, which survives JARVIS restarting - and it restarts more often than you notice.
"""
import re
import time

from core import journal

SKILL = {
    "name": "what_was_i_doing",
    "description": "Say what you were doing or what JARVIS has done recently - 'where was I', "
                   "'what was I doing', 'what did you do today', 'pick up where we left off'. "
                   "Also 'forget what I was doing' to clear it.",
    "triggers": [
        r"\bwhat\s+(?:was|were)\s+(?:i|we)\s+doing\b",
        r"\bwhere\s+(?:was|were)\s+(?:i|we)\b",
        r"\bwhat\s+(?:did|have)\s+(?:you|i|we)\s+(?:do|done|been\s+doing|ask(?:ed)?)\b",
        r"\b(?:pick\s+up|carry\s+on|continue)\b[^.]*\b(?:where|from)\b",
        r"\bremind\s+me\s+what\s+(?:i|we)\b",
        r"\bforget\s+what\s+(?:i|we)\s+(?:was|were)\s+doing\b",
        r"\bclear\s+(?:my\s+)?(?:journal|history\s+of\s+what)\b",
    ],
    "version": 1,
    "origin": "builtin",
}

_FORGET = re.compile(r"\b(?:forget|clear|wipe|delete)\b", re.IGNORECASE)
_RESUME = re.compile(r"\b(?:where\s+(?:was|were)|pick\s+up|carry\s+on|continue)\b", re.IGNORECASE)


def run(request, context):
    if _FORGET.search(request):
        if context.get("dry_run"):
            return "Would forget everything I've written down about what you were doing."
        gone = journal.forget()
        return f"Forgotten - {gone} things wiped." if gone else "There was nothing written down."

    if context.get("dry_run"):
        return "Would tell you what you were doing, from the journal."

    entries = journal.read()
    now = time.time()
    if _RESUME.search(request):
        return journal.carry_on(entries, now)
    return journal.recap(entries, now, request)
