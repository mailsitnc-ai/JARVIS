"""Has the machine been asleep? - so the interface can greet you properly, and only once.

He asked for the full startup sequence on the first summon after opening the laptop, and a shorter
flourish every other time he opens the panel. That needs one fact nothing here had: whether this is
the first time today that JARVIS has been looked at, or the fifth.

There is no need to ask macOS. The daemon is already running a loop; all it has to do is write down
the time every so often. When it next writes and finds the previous mark is much older than the gap
it writes at, the only explanations are that the machine was asleep or that JARVIS was not running -
and both of those are exactly the moment to play the long version.

Deliberately not `pmset -g log`: that is a shell-out, it is slow, it changes format between macOS
releases, and it would make a cosmetic flourish depend on parsing a system log.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

BEAT = 60.0          # how often the daemon writes the mark
SLEPT = 420.0        # a gap longer than this means it slept, or JARVIS was not running
FULL, SHORT = "boot", "wake"


def path() -> Path:
    from .oslayer import user_data_dir

    return Path(user_data_dir()) / "waking.json"


def _read() -> dict:
    try:
        data = json.loads(path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write(data: dict) -> None:
    try:
        path().parent.mkdir(parents=True, exist_ok=True)
        tmp = path().with_suffix(".tmp")
        tmp.write_text(json.dumps(data, default=str), encoding="utf-8")
        tmp.replace(path())
    except OSError:
        pass


def started(now: float | None = None) -> None:
    """JARVIS itself has just started. That owes a full greeting, however briefly it was away.

    The sleep rule alone was not enough and the reason is obvious in hindsight: quitting JARVIS and
    starting it again takes twenty seconds, nowhere near the seven minutes that means the machine was
    off - so the thing that most feels like a fresh start produced the shortest possible greeting.
    """
    now = time.time() if now is None else float(now)
    _write({**_read(), "at": now, "pending": True, "why": "jarvis started"})


def beat(now: float | None = None, slept: float = SLEPT) -> bool:
    """Write the mark. Returns True if it looks like the machine was away since the last one.

    The very first beat after an install is NOT a waking: there is no previous mark to be far from,
    and greeting a fresh install with "welcome back" is a small lie that is easy not to tell.
    """
    now = time.time() if now is None else float(now)
    was = _read()
    last = float(was.get("at") or 0)
    away = bool(last) and (now - last) > float(slept)
    data = {**was, "at": now}
    if away:
        data["pending"] = True
        data["slept_for"] = round(now - last)
    _write(data)
    return away


def pending() -> bool:
    """Is a full greeting owed, without taking it?"""
    return bool(_read().get("pending"))


def greeting() -> str:
    """"boot" if the machine has been away since the last greeting, else "wake". Taking it clears it.

    Taken rather than read, because the long sequence is owed once. Opening the panel, closing it and
    opening it again should give the short one - which is what he asked for, and also the only version
    that is tolerable to sit through twice.
    """
    data = _read()
    if data.get("pending"):
        data.pop("pending", None)
        data["greeted"] = time.time()
        _write(data)
        return FULL
    return SHORT


def owe_a_greeting() -> None:
    """Make the next open play the long version. For the first run after an install, and for tests."""
    _write({**_read(), "pending": True})


def start(every: float = BEAT):
    """Keep the mark fresh for as long as JARVIS is up. Returns the thread."""
    import threading

    def loop():
        while True:
            try:
                beat()
            except Exception:
                pass
            time.sleep(max(5.0, float(every)))

    thread = threading.Thread(target=loop, name="jarvis-waking", daemon=True)
    thread.start()
    return thread
