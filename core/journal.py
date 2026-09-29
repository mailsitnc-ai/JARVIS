"""What you have had JARVIS do, kept, so it can be asked about later.

Until now JARVIS forgot everything the moment it restarted - and it restarts whenever the Mac sleeps
badly, whenever a setting changes, whenever I touch it. "What was I doing?" had no answer, which is
a strange gap in something meant to be an assistant: the one thing a good one remembers is what you
were in the middle of.

One line per request, on disk, capped by age and by count. Deliberately not a transcript: the request,
a short form of the answer, and when. Enough to pick something back up, not enough to be a diary.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

KEEP = 400          # lines
DAYS = 30.0         # and nothing older than this, whichever comes first
ANSWER = 220        # how much of the answer is worth keeping


def _store() -> Path:
    from core.oslayer import user_data_dir

    return Path(user_data_dir()) / "journal.jsonl"


def note(request: str, answer: str = "", where: str = "", when: float | None = None) -> dict | None:
    """Write down one thing that was asked. Returns the entry, or None if there was nothing to keep."""
    asked = str(request or "").strip()
    if not asked:
        return None
    entry = {"at": float(when if when is not None else time.time()), "asked": asked[:400],
             "answer": str(answer or "").strip()[:ANSWER], "where": str(where or "")}
    try:
        with _store().open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry) + "\n")
    except OSError:
        return None
    return entry


def read(now: float | None = None) -> list[dict]:
    """Everything still worth keeping, oldest first. Prunes as it goes."""
    now = time.time() if now is None else now
    try:
        lines = _store().read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    kept = []
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict) and now - float(entry.get("at") or 0) <= DAYS * 86400:
            kept.append(entry)
    kept = kept[-KEEP:]
    if len(kept) != len(lines):
        try:
            _store().write_text("".join(json.dumps(e) + "\n" for e in kept), encoding="utf-8")
        except OSError:
            pass
    return kept


def forget() -> int:
    gone = len(read())
    try:
        _store().unlink()
    except OSError:
        pass
    return gone


# ---- the pure part: turning entries into an answer ---------------------------------------------

def when_words(seconds: float) -> str:
    """How long ago, the way a person would say it."""
    if seconds < 90:
        return "just now"
    if seconds < 3600:
        return f"{int(seconds // 60)} minutes ago"
    if seconds < 86400:
        hours = int(seconds // 3600)
        return "an hour ago" if hours == 1 else f"{hours} hours ago"
    days = int(seconds // 86400)
    return "yesterday" if days == 1 else f"{days} days ago"


def since_for(request: str, now: float) -> float:
    """The earliest time the question is asking about."""
    text = str(request or "").lower()
    if "yesterday" in text:
        return now - 2 * 86400
    if "week" in text:
        return now - 7 * 86400
    if "today" in text or "morning" in text:
        return now - 16 * 3600
    return now - 8 * 3600


def last_thing(entries: list[dict]) -> dict | None:
    return entries[-1] if entries else None


def recap(entries: list[dict], now: float, request: str = "") -> str:
    """What to say when asked what you were doing."""
    if not entries:
        return ("I have nothing written down yet, sir - I only started keeping track recently, and "
                "I forget nothing on purpose and everything by accident.")
    since = since_for(request, now)
    recent = [e for e in entries if float(e.get("at") or 0) >= since]
    if not recent:
        last = last_thing(entries)
        return (f"Nothing in that window, sir. The last thing was {when_words(now - last['at'])}: "
                f"{last['asked']}")
    if len(recent) == 1:
        one = recent[0]
        return f"{when_words(now - one['at']).capitalize()} you asked me to {one['asked']}."
    lines = [f"  {when_words(now - e['at'])}: {e['asked']}" for e in recent[-8:]]
    head = f"Here's what we've been doing ({len(recent)} things):"
    return head + "\n" + "\n".join(lines)


def carry_on(entries: list[dict], now: float) -> str:
    """What to say to 'where was I' / 'pick up where we left off'."""
    last = last_thing(entries)
    if last is None:
        return "I don't have anything to pick up, sir - nothing is written down yet."
    words = when_words(now - float(last.get("at") or now))
    answered = f" I said: {last['answer']}" if last.get("answer") else ""
    return f"You were {words} on: {last['asked']}.{answered}"
