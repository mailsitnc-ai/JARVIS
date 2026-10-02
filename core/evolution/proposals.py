"""Changes JARVIS wants to make, waiting for a yes.

The loop notices things constantly - a skill that keeps crashing, a request nothing could handle, a
sentence where it told you it couldn't do something. Acting on every one of those immediately would be
alarming; forgetting them is what it did before. So they become proposals: written down, deduplicated,
and either applied by a kind of change that has earned the right to, or held until you look.

A proposal carries its evidence. "Repair weather_fetch" is a demand; "repair weather_fetch - it has
crashed 4 times in its last 9 runs, most recently on 'weather in reykjavik'" is an argument, and you
can tell at a glance whether it is a good one.
"""
from __future__ import annotations

import json
import time
import uuid
from pathlib import Path

from . import clock

KEEP = 120           # proposals remembered
SAME_AGAIN = 3.0     # days before the same proposal is raised afresh rather than bumped
STATES = ("pending", "approved", "rejected", "applied", "failed", "stale")


def path() -> Path:
    from .ledger import home

    return home() / "proposals.json"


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
        tmp.write_text(json.dumps(rows[-KEEP:], indent=1, default=str), encoding="utf-8")
        tmp.replace(path())
    except OSError:
        pass


def propose(kind: str, target: str, why: str, *, evidence: list | None = None,
            needs_person: bool = False, request: str = "", now: float | None = None) -> dict:
    """Raise a proposal, or bump the one already standing for the same thing.

    Bumping rather than duplicating matters: a skill that crashes every day would otherwise fill the
    list with thirty copies of the same sentence, and a list nobody can read is a list nobody reads.
    """
    now = clock.now() if now is None else float(now)
    rows = _load()
    for row in rows:
        if (row.get("kind") == kind and row.get("target") == target
                and row.get("state") == "pending"
                and now - float(row.get("raised") or 0) < SAME_AGAIN * 86400):
            row["seen"] = int(row.get("seen") or 1) + 1
            row["why"] = why
            row["last"] = now
            if evidence:
                row["evidence"] = (list(row.get("evidence") or []) + list(evidence))[-6:]
            _save(rows)
            return row
    entry = {"id": uuid.uuid4().hex[:8], "kind": str(kind), "target": str(target),
             "why": str(why)[:400], "evidence": list(evidence or [])[-6:],
             "needs_person": bool(needs_person), "request": str(request)[:300],
             "state": "pending", "raised": now, "last": now, "seen": 1}
    rows.append(entry)
    _save(rows)
    from . import ledger

    ledger.log("proposed", ref=entry["id"], kind=kind, target=target, why=why[:200],
               needs_person=bool(needs_person))
    return entry


def pending() -> list[dict]:
    return [r for r in _load() if r.get("state") == "pending"]


def get(proposal_id: str) -> dict | None:
    wanted = str(proposal_id or "").strip().lower()
    rows = _load()
    exact = next((r for r in rows if r.get("id") == wanted), None)
    if exact:
        return exact
    near = [r for r in rows if str(r.get("id", "")).startswith(wanted)] if wanted else []
    return near[0] if len(near) == 1 else None


def mark(proposal_id: str, state: str, detail: str = "") -> dict | None:
    if state not in STATES:
        raise ValueError(f"state is one of {', '.join(STATES)}")
    rows = _load()
    for row in rows:
        if row.get("id") == proposal_id:
            row["state"] = state
            row["detail"] = str(detail)[:300]
            row["settled"] = clock.now()
            _save(rows)
            from . import ledger

            ledger.log("proposal_" + state, ref=proposal_id, kind=row.get("kind"),
                       target=row.get("target"), detail=detail[:200])
            return row
    return None


def stale(days: float = 30.0, now: float | None = None) -> int:
    """Forget what has been pending for a month. Returns how many were let go."""
    now = clock.now() if now is None else float(now)
    gone = 0
    for row in _load():
        if row.get("state") == "pending" and now - float(row.get("raised") or 0) > days * 86400:
            mark(row["id"], "stale", f"nobody looked at it for {days:.0f} days")
            gone += 1
    return gone
