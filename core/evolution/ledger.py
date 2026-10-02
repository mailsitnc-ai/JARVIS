"""Every decision the evolution loop makes, written down once and never edited.

The point of an append-only record is that it survives the thing it is recording. If JARVIS rolls back a
change, retires a skill, or decides a repair made things worse, the reasoning has to outlive the code it
was reasoning about - otherwise "why is this skill gone?" has no answer six weeks later, and a loop that
can rewrite its own history can hide its own mistakes.

One JSON line per entry, capped by age and count like the journal, because a log nobody can read is a
log nobody reads.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from . import clock

KEEP = 2000          # entries
DAYS = 180.0         # and nothing older than six months


def home() -> Path:
    from ..oslayer import user_data_dir

    return Path(user_data_dir()) / "evolution"


def path() -> Path:
    return home() / "ledger.jsonl"


def log(event: str, **fields) -> dict:
    """Write one entry. Never raises: the loop must not fall over because the disk is full.

    The first argument is `event`, not `kind`, because half the things worth recording have a "kind" of
    their own - a probation entry, a proposal - and a parameter that collides with its own payload is a
    trap laid for the next caller.
    """
    entry = {"at": clock.now(), "event": str(event)}
    for key, value in fields.items():
        try:
            json.dumps(value, default=str)
            entry[key] = value
        except (TypeError, ValueError):
            entry[key] = str(value)[:300]
    try:
        home().mkdir(parents=True, exist_ok=True)
        with path().open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")
    except OSError:
        pass
    return entry


def read(event: str = "", since: float = 0.0, limit: int = 200) -> list[dict]:
    """Entries, newest first. `event` filters; `since` is an epoch time."""
    try:
        lines = path().read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out = []
    for line in reversed(lines):
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if not isinstance(entry, dict):
            continue
        if event and entry.get("event") != event:
            continue
        if since and float(entry.get("at") or 0) < since:
            continue
        out.append(entry)
        if len(out) >= max(1, int(limit)):
            break
    return out


def prune(now: float | None = None) -> int:
    """Drop what is too old or too much. Returns how many entries were let go."""
    now = clock.now() if now is None else float(now)
    try:
        lines = path().read_text(encoding="utf-8").splitlines()
    except OSError:
        return 0
    kept = []
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if now - float(entry.get("at") or 0) <= DAYS * 86400:
            kept.append(line)
    kept = kept[-KEEP:]
    if len(kept) == len(lines):
        return 0
    try:
        tmp = path().with_suffix(".tmp")
        tmp.write_text("\n".join(kept) + ("\n" if kept else ""), encoding="utf-8")
        tmp.replace(path())
    except OSError:
        return 0
    return len(lines) - len(kept)
