"""How every skill actually behaves once it is out of the sandbox.

Verification says a skill works on the day it is built. Telemetry says whether it still does. The two
failures are weighed apart on purpose:

    a crash        the skill raised. Unambiguous, and always the skill's fault.
    an error answer  the skill returned, politely, something that is really a failure - "I couldn't
                   work that out", "something went wrong". Softer evidence, because sometimes that is
                   the honest and correct answer to a daft request, so it counts for less.

A skill that crashes twice in ten runs needs repairing. A skill that says "I couldn't" twice in ten runs
might be doing its job. Treating those the same is how a system teaches itself to swallow errors.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

from . import clock

KEEP = 40            # runs remembered per skill
CRASH = 1.0          # what a crash counts for when judging health
ERROR = 0.45         # ... and what a politely-worded failure counts for

# An answer that is really a failure wearing a sentence.
LOOKS_LIKE_FAILURE = re.compile(
    r"\btraceback\b|\bno module named\b|\bis not defined\b|\bhas no attribute\b|"
    r"\b(?:name|type|attribute|key|index|value|import|runtime|zerodivision)error\b|"
    r"\bfailed to \w|\ban? (?:unexpected )?error occurred\b|\bskill '[^']+' failed\b|"
    r"\bcouldn'?t (?:work|do|complete|manage)\b|\bwent wrong\b", re.IGNORECASE)


def path() -> Path:
    from .ledger import home

    return home() / "telemetry.json"


def _load() -> dict:
    try:
        data = json.loads(path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _save(data: dict) -> None:
    try:
        path().parent.mkdir(parents=True, exist_ok=True)
        tmp = path().with_suffix(".tmp")
        # Written once per skill run, so the same rule as service.py: no indent, because indent costs
        # json's C encoder and this is on the path of every reply.
        tmp.write_text(json.dumps(data, default=str), encoding="utf-8")
        tmp.replace(path())
    except OSError:
        pass


def record(skill: str, *, request: str = "", crashed: bool = False, answer: str = "",
           seconds: float = 0.0, now: float | None = None) -> dict:
    """One run of one skill. Returns the entry written."""
    name = str(skill or "").strip()
    if not name:
        return {}
    bad = bool(crashed) or bool(LOOKS_LIKE_FAILURE.search(str(answer or "")))
    entry = {"at": float(now if now is not None else clock.now()),
             "ok": not bad, "crashed": bool(crashed),
             "ask": str(request or "")[:160], "secs": round(float(seconds), 2)}
    if bad:
        entry["said"] = str(answer or "")[:200]
    data = _load()
    runs = list(data.get(name) or [])
    runs.append(entry)
    data[name] = runs[-KEEP:]
    _save(data)
    return entry


def runs(skill: str, limit: int = KEEP) -> list[dict]:
    return list(_load().get(str(skill or ""), []))[-max(1, int(limit)):]


def health(skill: str, window: int = 20) -> dict:
    """How this skill has been doing lately. `trouble` is 0.0 (fine) to 1.0 (failing every time)."""
    recent = runs(skill, window)
    if not recent:
        return {"skill": skill, "runs": 0, "crashes": 0, "errors": 0, "trouble": 0.0}
    crashes = sum(1 for r in recent if r.get("crashed"))
    errors = sum(1 for r in recent if not r.get("ok") and not r.get("crashed"))
    weighted = crashes * CRASH + errors * ERROR
    return {"skill": skill, "runs": len(recent), "crashes": crashes, "errors": errors,
            "trouble": round(min(1.0, weighted / len(recent)), 3)}


def crash_inputs(skill: str, limit: int = 5) -> list[str]:
    """The real requests that made this skill raise - the ones worth becoming permanent cases."""
    return [r["ask"] for r in reversed(runs(skill)) if r.get("crashed") and r.get("ask")][:limit]


def worst(limit: int = 5, least_runs: int = 3) -> list[dict]:
    """The skills in most trouble, worst first. A skill nobody has run is not in trouble, it is idle."""
    rows = [health(name) for name in _load()]
    rows = [r for r in rows if r["runs"] >= least_runs and r["trouble"] > 0]
    rows.sort(key=lambda r: (-r["trouble"], -r["crashes"]))
    return rows[:max(1, int(limit))]


def idle(days: float = 60.0, now: float | None = None) -> list[str]:
    """Skills nothing has used in a long time - candidates for retirement, never for deletion here."""
    now = clock.now() if now is None else float(now)
    out = []
    for name, entries in _load().items():
        if entries and now - float(entries[-1].get("at") or 0) > days * 86400:
            out.append(name)
    return sorted(out)


def forget(skill: str = "") -> int:
    data = _load()
    if skill:
        gone = len(data.pop(str(skill), []))
        _save(data)
        return gone
    _save({})
    return sum(len(v) for v in data.values())
