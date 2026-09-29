"""Ask JARVIS to keep an eye on something and tell you when it happens.

"tell me when the download's done", "let me know when the build finishes", "tell me when this page
changes". The watching goes on in the background and survives JARVIS restarting, because "tell me
when it's finished" is a promise.
"""
import re

from core import paths, watch

SKILL = {
    "name": "watch_for",
    "description": "Keep an eye on something and tell you when it happens: a download or file "
                   "finishing, a command or app finishing, or a web page changing. Also 'what are "
                   "you watching' and 'stop watching that'.",
    "triggers": [
        r"\b(?:tell|let)\s+me\s+(?:know\s+)?when\b",
        r"\b(?:notify|alert|ping)\s+me\s+when\b",
        r"\bwatch\s+(?:for|this|that|the)\b",
        r"\bkeep\s+an\s+eye\s+on\b",
        r"\bwhat\s+are\s+you\s+watching\b",
        r"\bstop\s+watching\b",
    ],
    "version": 1,
    "origin": "builtin",
}

_URL = re.compile(r"https?://[^\s\"'<>]+", re.IGNORECASE)
_DOWNLOAD = re.compile(r"\bdownload(?:ing|s|ed)?\b", re.IGNORECASE)
_FINISHES = re.compile(r"\b(?:finish(?:es|ed)?|done|complete[sd]?|end[s]?|stops?)\b", re.IGNORECASE)
_CHANGES = re.compile(r"\b(?:change[sd]?|updates?|differs?|new)\b", re.IGNORECASE)
_STOP = re.compile(r"\bstop\s+watching\s*(.*)$", re.IGNORECASE)
_LIST = re.compile(r"\bwhat\s+are\s+you\s+watching\b", re.IGNORECASE)


def plan(request: str) -> tuple[str, str, str]:
    """What to watch, from what was said: (kind, what, how to say it back). ('', '', why not)."""
    text = str(request or "").strip()

    url = _URL.search(text)
    if url and (_CHANGES.search(text) or "page" in text.lower() or "site" in text.lower()):
        return "page", url.group(0), f"{url.group(0)} changing"

    path = paths.find(text)
    if path and _DOWNLOAD.search(text) and "download" in path.lower():
        # "the download" means whatever is arriving, not whatever arrived last. The reference
        # resolver helpfully rewrites "the download" into the last file it saw, which is usually
        # one that finished hours ago - and a watch on a finished file fires at once and lies.
        return "file", "~/Downloads", "the download finishing"
    if path:
        return "file", path, f"{path.rsplit('/', 1)[-1].rsplit(chr(92), 1)[-1]} finishing"

    if _DOWNLOAD.search(text):
        return "file", "~/Downloads", "the download finishing"

    named = re.search(r"\b(?:when|until)\s+(?:the\s+|my\s+)?([\w .\-]{2,40}?)\s+"
                      r"(?:is\s+|has\s+)?(?:finish|done|complete|end|stop)", text, re.IGNORECASE)
    if named:
        what = named.group(1).strip()
        return "command", what, f"{what} finishing"

    if url:
        return "page", url.group(0), f"{url.group(0)} changing"
    return "", "", ("I can watch a file or download finishing, a command or app finishing, or a page "
                    "changing. Tell me which, for example 'tell me when the download's done'.")


def run(request, context):
    if _LIST.search(request):
        return watch.describe()

    stop = _STOP.search(request)
    if stop:
        which = stop.group(1).strip().strip(".!?") if stop.group(1) else ""
        if which in ("", "that", "it", "everything", "all", "them", "all of it"):
            gone = watch.forget()
            return f"Stopped watching {'everything' if gone else 'nothing - I had nothing on'}."
        gone = watch.forget(which)
        return f"Stopped watching {which}." if gone else f"I wasn't watching {which}."

    kind, what, said = plan(request)
    if not kind:
        return said
    if context.get("dry_run"):
        return f"Would watch for {said}."
    watch.add(kind, what, said)
    return f"Watching for {said}. I'll tell you."
