"""Change JARVIS by telling it to.

"remember that the deploy key is in 1Password", "call me Shivam", "be less chatty", "from now on always
show me the diff first". Each of those is a different file, and this works out which:

    remember / note / don't forget  -> MEMORY.md    a durable fact about him or his work
    call me / your name is          -> IDENTITY.md  what it is and what it calls him
    be more / stop / from now on    -> SOUL.md      how it behaves, for good

Deliberately no model call. The wording is matched, the sentence is filed, and that is all - so it works
with the wi-fi off, and so a fact he dictated comes back exactly as he said it rather than as a small
model's paraphrase of it. The heartbeat (core/heartbeat.py) is the half-hourly pass that tidies and merges;
this is him saying it directly, and what he says goes in verbatim.

Every write is recorded with the previous text, so `jarvis soul history` shows it and
`jarvis soul revert <file>` undoes it.
"""
import re

from core import soul

SKILL = {
    "name": "shape_yourself",
    "description": "Change JARVIS itself by telling it to - 'remember that ...' files a durable fact, "
                   "'call me X' or 'your name is X' changes its identity, 'be less chatty' / 'from now "
                   "on always ...' changes how it behaves for good. Also 'what do you remember' and "
                   "'what are you like' to read it back.",
    "triggers": [
        r"\bremember\s+(?:that|this|it\s+that)\b",
        r"^\s*remember\s*[:,]",
        r"\b(?:note|don'?t\s+forget)\s+that\b",
        r"\bkeep\s+in\s+mind\s+that\b",
        r"\bcall\s+me\b",
        r"\byour\s+name\s+is\b",
        r"\bfrom\s+now\s+on\b",
        r"\b(?:be|sound|act)\s+(?:more|less)\s+\w+",
        r"\bstop\s+(?:being|saying|calling|doing)\b",
        r"\byou\s+should\s+(?:always|never)\b",
        r"\bwhat\s+do\s+you\s+remember\b",
        r"\bwhat\s+are\s+you\s+like\b",
        r"\bwho\s+are\s+you\s+again\b",
    ],
    "version": 1,
    "origin": "builtin",
}

# Reading it back, rather than writing to it.
_RECALL_FACTS = re.compile(r"\bwhat\s+do\s+you\s+remember\b", re.IGNORECASE)
_RECALL_SELF = re.compile(r"\bwhat\s+are\s+you\s+like\b|\bwho\s+are\s+you\s+again\b", re.IGNORECASE)

# "remember to call the dentist" is a reminder, not a fact about him - that is the reminders skill's job,
# and filing it here would mean it never goes off.
_A_REMINDER = re.compile(r"^to\s+\w", re.IGNORECASE)

# Which file a sentence belongs to, and the part of it that is the actual instruction. Order matters:
# "from now on remember that ..." is a fact, not a change of character, so MEMORY is tried first.
_KINDS = (
    ("memory", re.compile(r"(?:^|\b)(?:please\s+)?(?:remember|note|keep\s+in\s+mind|don'?t\s+forget)\s*"
                          r"(?:that|this|it\s+that)?\s*[:,]?\s*(?P<what>.+)", re.IGNORECASE | re.DOTALL)),
    ("identity", re.compile(r"\b(?:call\s+me|your\s+name\s+is)\s+(?P<what>.+)", re.IGNORECASE | re.DOTALL)),
    ("soul", re.compile(r"(?:\bfrom\s+now\s+on\b|\byou\s+should\s+(?:always|never)\b|"
                        r"\b(?:be|sound|act)\s+(?:more|less)\b|\bstop\s+(?:being|saying|calling|doing)\b)",
                        re.IGNORECASE)),
)

_HEADING = {"memory": "## Told to me", "identity": "## Also", "soul": "## What he has asked for"}
_WHAT = {"memory": "I'll remember", "identity": "noted", "soul": "I'll be"}


def _clean(text):
    """The instruction on its own: no trailing politeness, no full stop doing nothing."""
    out = re.sub(r"\s+", " ", str(text or "")).strip()
    out = re.sub(r"^(?:please\s+|that\s+|,\s*)+", "", out, flags=re.IGNORECASE).strip()
    out = re.sub(r"[\s,]*\b(?:please|thanks|thank\s+you|ok(?:ay)?)\s*[.!]*$", "", out, flags=re.IGNORECASE)
    return out.strip().rstrip(".").strip()


def classify(request):
    """(which file, what to write) - or (None, "") when nothing here is an instruction."""
    text = str(request or "")
    for name, pattern in _KINDS:
        found = pattern.search(text)
        if not found:
            continue
        if name == "soul":            # the whole sentence is the instruction; there is no tail to take
            what = _clean(re.sub(r"^\s*(?:and\s+)?(?:please\s+)?", "", text, flags=re.IGNORECASE))
        else:
            what = _clean(found.group("what"))
        if name == "memory" and _A_REMINDER.match(what):
            return None, ""
        if len(what) >= 2:
            return name, what
    return None, ""


def _file_under(body, heading, line):
    """Put one line under its heading, making the heading if it isn't there. Returns the whole file."""
    text = str(body or "").rstrip()
    bullet = f"- {line}"
    if bullet.lower() in text.lower():
        return None                                  # already says exactly that
    if heading in text:
        head, _, tail = text.partition(heading)
        return f"{head}{heading}\n{bullet}{tail}".rstrip() + "\n"
    return f"{text}\n\n{heading}\n{bullet}\n"


def _facts():
    memory = soul.body("memory")
    if not memory:
        return ("Nothing filed yet, sir - tell me to remember something, or leave me half an hour with "
                "the journal and I'll work some out myself.")
    return memory


def _self():
    """What it is like, in its own words - the manner it keeps, not the facts it holds."""
    identity = soul.body("identity")
    manner = soul.body("soul")
    first = "\n".join([line for line in manner.splitlines() if line.strip()][:8])
    return (f"{identity}\n\n{first}\n\n(All of it: `jarvis soul read soul`. You can change it by "
            "telling me to - \"be less chatty\", \"from now on ...\".)").strip()


def run(request, context):
    text = str(request or "")
    if _RECALL_FACTS.search(text):
        return _facts()
    if _RECALL_SELF.search(text):
        return _self()

    which, what = classify(request)
    if which is None:
        return None                                  # a trigger caught it by accident; let JARVIS carry on

    if context.get("dry_run"):
        return f"Would write \"{what}\" into my {which.upper()}.md."

    body = _file_under(soul.read(which), _HEADING[which], what)
    if body is None:
        return f"Already in my {which.upper()}.md, sir - nothing to change."
    result = soul.write(which, body, why=f"he said: {str(request).strip()[:120]}")
    if not result.get("ok"):
        return f"I couldn't write that down, sir - {result.get('detail')}."
    return f"{_WHAT[which]}: {what}. (In my {which.upper()}.md - `jarvis soul revert {which}` undoes it.)"
