"""Things you have asked JARVIS to keep an eye on, so you don't have to.

"Tell me when the download is done." "Let me know when that build finishes." "Tell me when this page
changes." An assistant that only answers when spoken to is a search box with manners; the difference
is noticing.

Three kinds, because three are the ones that can be done honestly on this machine:

  * a FILE arriving or changing - which is what "the download is done" really means
  * a COMMAND or app finishing - what "the build is done" really means
  * a PAGE changing - fetched now and then, compared by fingerprint, never stored

Watches outlive a restart: they are written down, because "tell me when it's finished" is a promise
and JARVIS restarting is not your problem. The checking itself is pure: readings in, alerts out, no
clock and no filesystem, so all of it can be tested.
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
import time
import uuid
from pathlib import Path

GAP = 20.0               # how often the watches are looked at
PATIENCE = 7 * 86400     # a watch nobody ever satisfies is dropped after a week
SETTLE = 6.0             # a growing file has to hold still this long before it counts as finished


def _store() -> Path:
    from core.oslayer import user_data_dir

    return Path(user_data_dir()) / "watching.json"


def load() -> list[dict]:
    try:
        rows = json.loads(_store().read_text(encoding="utf-8"))
        return [r for r in rows if isinstance(r, dict)]
    except (OSError, ValueError):
        return []


def save(watches: list[dict]) -> None:
    try:
        _store().write_text(json.dumps(watches, indent=2), encoding="utf-8")
    except OSError:
        pass


def add(kind: str, what: str, said: str = "") -> dict:
    """Start watching something. Returns the watch."""
    watch = {"id": uuid.uuid4().hex[:8], "kind": kind, "what": what, "said": said or what,
             "since": time.time(), "seen": None, "still_since": 0.0}
    watches = load()
    watches.append(watch)
    save(watches)
    return watch


def forget(which: str = "") -> int:
    """Stop watching one thing, or everything. Returns how many were dropped."""
    watches = load()
    if not which:
        save([])
        return len(watches)
    keep = [w for w in watches
            if which not in (w.get("id"), w.get("what")) and which.lower() not in w.get("said", "").lower()]
    save(keep)
    return len(watches) - len(keep)


def describe(watches: list[dict] | None = None) -> str:
    watches = load() if watches is None else watches
    if not watches:
        return "I'm not watching anything at the moment."
    lines = [f"  - {w.get('said') or w.get('what')}" for w in watches]
    return "I'm watching:\n" + "\n".join(lines)


# ---- the pure part: a reading in, a verdict out -------------------------------------------------

def verdict(watch: dict, reading, now: float) -> tuple[bool, str]:
    """Has this watch come true? Returns (fired, what to say).

    `reading` is whatever that kind of watch looks at: the size of a file (or None if it isn't there
    yet), whether a command is still running, or a fingerprint of a page.
    """
    kind = watch.get("kind")
    said = watch.get("said") or watch.get("what") or "it"

    if kind == "file":
        if reading is None:
            watch["still_since"] = 0.0
            return False, ""
        if reading != watch.get("seen"):
            watch["seen"] = reading
            watch["still_since"] = now       # still arriving: the size keeps changing
            return False, ""
        if watch.get("still_since") and now - watch["still_since"] >= SETTLE:
            return True, f"Sir, {said} has finished - it stopped growing at {reading:,} bytes."
        return False, ""

    if kind == "command":
        if reading:                          # still running
            watch["seen"] = True
            return False, ""
        if not watch.get("seen"):            # never saw it start: don't claim it finished
            return False, ""
        return True, f"Sir, {said} has finished."

    if kind == "page":
        if reading is None:
            return False, ""
        if watch.get("seen") is None:
            watch["seen"] = reading
            return False, ""
        if reading != watch["seen"]:
            watch["seen"] = reading
            return True, f"Sir, {said} has changed."
        return False, ""

    return False, ""


def stale(watch: dict, now: float) -> bool:
    return now - float(watch.get("since") or now) > PATIENCE


# ---- the part that touches the world ------------------------------------------------------------

def read_file(target: str):
    """The size of the file, or None if it isn't there. A folder means 'the newest thing in it'."""
    path = Path(target).expanduser()
    try:
        if path.is_dir():
            files = [f for f in path.iterdir() if f.is_file() and not f.name.startswith(".")]
            if not files:
                return None
            newest = max(files, key=lambda f: f.stat().st_mtime)
            return newest.stat().st_size
        return path.stat().st_size if path.exists() else None
    except OSError:
        return None


def read_command(pattern: str) -> bool:
    """Is anything matching this still running?"""
    import subprocess

    safe = pattern if "[" in pattern else (pattern[:1] and f"[{pattern[0]}]{pattern[1:]}")
    try:
        done = subprocess.run(["pgrep", "-f", safe or pattern], capture_output=True, text=True, timeout=5)
        return bool(done.stdout.strip())
    except (OSError, subprocess.SubprocessError):
        return False


def read_page(url: str):
    """A fingerprint of the page, never the page. Nothing is stored but 32 characters of hash."""
    from core.llm_router import http_json

    try:
        import urllib.request

        request = urllib.request.Request(url, headers={"User-Agent": "JARVIS/1.0 (watching a page)"})
        with urllib.request.urlopen(request, timeout=20) as answer:
            body = answer.read(400_000)
    except Exception:
        return None
    text = re.sub(rb"\s+", b" ", re.sub(rb"<(script|style)[^>]*>.*?</\1>", b"", body,
                                        flags=re.S | re.I))
    return hashlib.sha256(text).hexdigest()[:32]


READERS = {"file": read_file, "command": read_command, "page": read_page}


def sweep(now: float | None = None) -> list[str]:
    """One pass over everything being watched. Returns whatever should be said out loud."""
    now = time.time() if now is None else now
    watches, saying, keep = load(), [], []
    for watch in watches:
        reader = READERS.get(watch.get("kind"))
        if reader is None or stale(watch, now):
            continue
        try:
            reading = reader(watch.get("what", ""))
        except Exception:
            reading = None
        fired, words = verdict(watch, reading, now)
        if fired:
            saying.append(words)
        else:
            keep.append(watch)
    if len(keep) != len(watches):
        save(keep)
    elif watches:
        save(watches)                        # remember what we have seen so far
    return saying


def start(settings, emit, speak) -> threading.Thread | None:
    """Look at the watches every so often, and say something when one comes true."""
    if not settings.get("watch.enabled", True):
        return None
    from core import oslayer

    def loop():
        time.sleep(25)                       # let JARVIS finish starting
        while True:
            try:
                for text in sweep():
                    emit(text)
                    oslayer.notify(text, "JARVIS")
                    if settings.get("alerts.speak", True):
                        speak(text)
            except Exception:
                pass
            time.sleep(GAP)

    thread = threading.Thread(target=loop, name="jarvis-watching", daemon=True)
    thread.start()
    return thread
