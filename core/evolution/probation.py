"""A change is watched after it lands, and taken back if it turned out worse.

Verification happens before a change goes in, against the cases somebody thought of. Probation happens
after, against whatever you actually do next. They catch different things: the sandbox catches a skill
that is broken, probation catches one that is subtly worse than the thing it replaced.

The distinction that makes this usable rather than maddening is the one between *worse* and *not yet
better*. A repair for a crashing skill that still crashes has not fixed anything - but rolling it back
restores a skill that crashed just as much, which helps nobody and loses the attempt. So a repair is
reverted only when it is worse than what it replaced; one that merely failed to help is kept and marked
ineffective, so the next repair starts from a known-bad rather than trying the same thing again.
"""
from __future__ import annotations

import json
import time
import uuid
from pathlib import Path

from . import clock

WATCH_RUNS = 8        # how many runs before a verdict
WATCH_DAYS = 14.0     # or this long, whichever comes first
WORSE_BY = 0.15       # how much more trouble counts as genuinely worse rather than noise


def path() -> Path:
    from .ledger import home

    return home() / "probation.json"


def _load() -> list[dict]:
    try:
        rows = json.loads(path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []


def _save(rows: list[dict]) -> None:
    try:
        path().parent.mkdir(parents=True, exist_ok=True)
        tmp = path().with_suffix(".tmp")
        tmp.write_text(json.dumps(rows, indent=1, default=str), encoding="utf-8")
        tmp.replace(path())
    except OSError:
        pass


def watching() -> list[dict]:
    return [r for r in _load() if r.get("state") == "watching"]


def start(kind: str, skill: str, *, before: dict | None = None, previous_code: str = "",
          why: str = "", runs_at_start: int | None = None, now: float | None = None) -> dict:
    """Put a change under watch. `before` is the health of what it replaced, if there was anything.

    `runs_at_start` is normally read straight off `before`, because the counter that will be read again
    later is the same one. A patch to JARVIS's own source is the exception: its "before" is a fortnight of
    turns while its "after" is counted from the restart, so the two are on different counters and the
    start has to be stated as zero rather than inferred.
    """
    now = clock.now() if now is None else float(now)
    # The seconds are not enough: two changes to one skill inside the same second collide, and then
    # one of them can never be settled because settle() finds the wrong row. The soak hit this in a
    # simulated hour; a real machine hits it whenever a repair follows a build quickly.
    entry = {"id": f"{skill}-{int(now)}-{uuid.uuid4().hex[:4]}", "kind": str(kind), "skill": str(skill),
             "started": now, "state": "watching", "why": str(why)[:300],
             "before": dict(before or {}),
             "runs_at_start": int((before or {}).get("runs") or 0) if runs_at_start is None
                              else max(0, int(runs_at_start)),
             "previous_code": previous_code or ""}
    rows = [r for r in _load() if not (r.get("skill") == skill and r.get("state") == "watching")]
    rows.append(entry)
    _save(rows[-60:])
    from . import ledger

    ledger.log("probation_started", ref=entry["id"], kind=kind, skill=skill, why=why)
    return entry


def verdict(entry: dict, after: dict, now: float | None = None) -> tuple[str, str]:
    """(what to do, why) for one watched change: "wait", "keep", "ineffective" or "revert"."""
    now = clock.now() if now is None else float(now)
    runs = int(after.get("runs") or 0) - int(entry.get("runs_at_start") or 0)
    old_enough = (now - float(entry.get("started") or 0)) >= WATCH_DAYS * 86400
    if runs < WATCH_RUNS and not old_enough:
        return "wait", f"{runs} run(s) since it landed; waiting for {WATCH_RUNS}"
    trouble = float(after.get("trouble") or 0.0)
    before = entry.get("before") or {}
    was = float(before.get("trouble") or 0.0) if before.get("runs") else None

    if was is None:                                   # brand new: nothing to be worse than
        if trouble >= 0.5:
            return "revert", f"it fails about {trouble:.0%} of the time and there was nothing before it"
        return "keep", f"settled in at {trouble:.0%} trouble over {runs} run(s)"
    if trouble > was + WORSE_BY:
        return "revert", f"worse than what it replaced ({trouble:.0%} trouble, was {was:.0%})"
    if trouble >= was - 0.01 and trouble > 0:
        # No better, no worse. Reverting would restore something equally bad and lose the attempt.
        return "ineffective", f"no better than before ({trouble:.0%} vs {was:.0%}) - kept, but it did not help"
    return "keep", f"better than before ({trouble:.0%} trouble, was {was:.0%})"


def settle(entry_id: str, outcome: str, why: str) -> dict | None:
    rows = _load()
    for row in rows:
        if row.get("id") == entry_id:
            row["state"] = outcome
            row["why_settled"] = why
            row["settled"] = clock.now()
            _save(rows)
            from . import ledger

            ledger.log("probation_" + outcome, ref=entry_id, skill=row.get("skill"),
                       kind=row.get("kind"), why=why)
            return row
    return None


def sweep(health_of, revert, now: float | None = None) -> list[str]:
    """Judge everything under watch. `health_of(skill)` and `revert(entry) -> bool` are injected, so
    the deciding is testable without a disk full of skills."""
    said = []
    for entry in watching():
        what, why = verdict(entry, health_of(entry["skill"]), now)
        if what == "wait":
            continue
        if what == "revert":
            done = False
            try:
                done = bool(revert(entry))
            except Exception as exc:
                why += f" (but the rollback failed: {exc})"
            settle(entry["id"], "reverted" if done else "revert_failed", why)
            said.append(f"Rolled back '{entry['skill']}': {why}" if done
                        else f"'{entry['skill']}' should go back but wouldn't: {why}")
        else:
            settle(entry["id"], what, why)
            if what == "ineffective":
                said.append(f"'{entry['skill']}' was repaired but is no better: {why}")
    return said


def record_for(skill: str) -> list[dict]:
    """Everything that has ever been watched for this skill, newest first."""
    return sorted([r for r in _load() if r.get("skill") == skill],
                  key=lambda r: float(r.get("started") or 0), reverse=True)
