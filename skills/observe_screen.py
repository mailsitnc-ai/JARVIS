"""Ask JARVIS about what is on your screen, and get an answer about your screen.

"what's this error", "summarise this", "what am I looking at", "what does this say" - the screen is
looked at once, in memory, and your actual question is the one that gets asked of it. Nothing is
written to disk: the frame is captured, sent once, and dropped. The old version saved a PNG into your
Pictures folder every time you asked, which is a strange price for a question.
"""
import re

from core.actions import ActionBroker

SKILL = {
    "name": "observe_screen",
    "description": "Answer a question about whatever is on your screen right now - 'what's on my "
                   "screen', 'what's this error', 'summarise this page', 'what am I looking at'. "
                   "The screen is looked at in memory and never saved.",
    "triggers": [
        r"\bwhat(?:'?s| is| am i)\b[^.]*\b(?:on\s+(?:my\s+)?(?:screen|browser|display|tab)|looking at)\b",
        r"\b(?:read|describe|observe|check|look at)\b[^.]*\b(?:my\s+)?(?:screen|browser|display|tab|page)\b",
        r"\bwhat\s+does\s+(?:my\s+)?(?:screen|browser|page)\b",
        r"^\W*(?:jarvis[,\s]+)?what(?:'?s| is)\s+(?:this|that)\b[^.]{0,40}$",
        r"\b(?:summarise|summarize|explain|translate)\s+(?:this|what(?:'?s| is) on)\b[^.]*"
        r"(?:\bscreen\b|\bpage\b|\bthis\b|$)",
        r"\bwhat(?:'?s| is)\s+(?:this|that)\s+(?:error|message|dialog|warning|code|screen)\b",
    ],
    "version": 2,
    "origin": "builtin",
}

# "what's this error" -> ask about the error, not for a tour of the desktop.
_ABOUT = (
    (r"\berror|exception|traceback|warning|crash|fail", 
     "There is an error or warning on this screen. Say exactly what it says, what it most likely "
     "means, and the first thing to try. Quote the key line."),
    (r"\bsummar(?:ise|ize)|\btl;?dr\b",
     "Summarise what is on this screen in a few sentences - the substance, not the furniture."),
    (r"\btranslate\b",
     "Translate the text on this screen into English, keeping the layout clear."),
    (r"\bbrowser|\btab\b|\bpage\b|\bsite\b|\burl\b",
     "This is a web browser. Say which site and page it is on, and summarise the main content."),
    (r"\bcode\b|\bfunction\b|\bbug\b",
     "There is code on this screen. Say what it does and point out anything obviously wrong."),
)

_FALLBACK = ("Describe what is on this screen: which app or page it is, and the substance of what is "
             "shown. Be concise and specific, and quote anything that looks important.")


def _actions(context):
    return context.get("actions") or ActionBroker(dry_run=bool(context.get("dry_run")))


def question_for(request: str) -> str:
    """What to ask the vision model, given what was asked of JARVIS."""
    text = str(request or "")
    for pattern, ask in _ABOUT:
        if re.search(pattern, text, re.IGNORECASE):
            return f"{ask}\n\nThe person asked: {text.strip()}"
    return f"{_FALLBACK}\n\nThe person asked: {text.strip()}"


def run(request, context):
    if context.get("dry_run"):
        return "Would look at the screen and answer from what is on it."
    from core.vision import available, describe_bytes

    if not available():
        return ("I can look at your screen, but I need a vision model to read it - "
                "add a Gemini key with `jarvis setkey gemini`.")
    raw, why = _actions(context).glance()
    if raw is None:
        return why
    answer = describe_bytes(raw, question_for(request), "jpeg")
    del raw                                   # the only copy, and it goes now
    return answer or "I couldn't make anything of what's on screen."
