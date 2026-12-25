"""The benchmark grows from real use, so it stops being three tasks someone wrote and becomes your work.

A fixed benchmark measures whatever its author thought of. The things JARVIS actually gets wrong are the
things you actually ask it, and it only finds those out by getting them wrong once. So every time a
forged skill fails its own verification and is then fixed, the input that caught the bug is kept - and
every time a live skill crashes on something real, that input becomes "must never crash on this again".

The cases that once caught a bug are kept first when the cap bites, because a case that has never failed
is a case that has never proved anything.
"""
from __future__ import annotations

import hashlib
import json
import random
import time
from pathlib import Path

from . import clock

# How many real requests the bank remembers. Raised from twelve, because twelve was a ceiling on how
# much of your actual use the benchmark could ever be made of - and the benchmark being narrow is the
# thing that stops it detecting an improvement rather than only a catastrophe.
#
# The cost is honest and worth naming: a run samples a subset, so a bigger bank means more variation in
# WHICH learned tasks a given run measures. That is why the bug-catchers are always included and the rest
# are sampled with a day-stable seed, and why the learned score carries a wider noise margin than the
# fixed one. A case that has caught a bug is the part that must not drift; the rest is breadth.
TASKS = 30           # most learned tasks kept
CASES = 14           # most cases per task
MIN_REQUEST = 12     # a request shorter than this is not a task, it is a word


def path() -> Path:
    from .ledger import home

    return home() / "cases.json"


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


def task_id(request: str) -> str:
    return hashlib.sha1(" ".join(str(request or "").lower().split()).encode()).hexdigest()[:10]


def tasks() -> list[dict]:
    return _load()


def learn(request: str, cases: list[dict], *, bug_cases: list[dict] | None = None,
          source: str = "forge") -> dict | None:
    """Keep what was learned about one real request. Returns the task, or None if there was nothing to keep."""
    asked = str(request or "").strip()
    bugs = list(bug_cases or [])
    good = list(cases or [])
    if len(asked) < MIN_REQUEST or not (good or bugs):
        return None
    rows = _load()
    tid = task_id(asked)
    row = next((r for r in rows if r.get("id") == tid), None)
    if row is None:
        row = {"id": tid, "request": asked, "cases": [], "bug_cases": [], "source": source,
               "added": clock.now(), "hits": 0}
        rows.append(row)
    seen = {json.dumps(c, sort_keys=True, default=str) for c in row["cases"] + row["bug_cases"]}
    for bucket, fresh in (("bug_cases", bugs), ("cases", good)):
        for case in fresh:
            key = json.dumps(case, sort_keys=True, default=str)
            if key not in seen:
                seen.add(key)
                row[bucket].append(case)
    row["bug_cases"] = row["bug_cases"][:CASES]
    row["cases"] = row["cases"][:max(0, CASES - len(row["bug_cases"]))]
    row["hits"] = int(row.get("hits") or 0) + 1
    if len(rows) > TASKS:
        # Evict the least valuable: nothing that ever caught a bug, asked least, oldest.
        rows.sort(key=lambda r: (bool(r.get("bug_cases")), int(r.get("hits") or 0), float(r.get("added") or 0)))
        rows = rows[len(rows) - TASKS:]
    _save(rows)
    from . import ledger

    ledger.log("case_learned", ref=tid, source=source,
               bug_cases=len(row["bug_cases"]), cases=len(row["cases"]))
    return row


def cases_for(request: str) -> list[dict]:
    """Everything known about this exact request, bug-catchers first - a regression suite for any repair."""
    row = next((r for r in _load() if r.get("id") == task_id(request)), None)
    return (list(row["bug_cases"]) + list(row["cases"])) if row else []


def remember_crash(request: str, ask: str) -> bool:
    """A real input that crashed a skill. From now on it must never crash it again."""
    return bool(learn(request, [], bug_cases=[{"ask": ask, "expect": {"no_crash": True}}], source="crash"))


QUOTABLE = 90        # a wrong answer longer than this cannot be quoted back reliably


def remember_correction(request: str, ask: str, wrong: str) -> bool:
    """You told it an answer was wrong. Keep the input, and keep the answer it must stop giving.

    This is the one case the benchmark could never write for itself. Verification knows what a skill
    should do only as far as somebody thought to say; a crash tells you an input is bad but not what a
    good answer looks like; and nothing in here can conjure the right answer out of "no, that's wrong".

    But it does know one thing for certain afterwards: *that* answer, to *that* request, is wrong. So the
    case is a negative one - never say this again - which is weaker than knowing the truth and far
    stronger than nothing, and it is checkable without asking a model to have an opinion.

    Only when the wrong answer is short enough to quote. A paragraph matched as a substring would fail on
    a line break or a reworded preamble, and a case that fails for the wrong reason teaches the forge to
    chase ghosts.
    """
    said = " ".join(str(wrong or "").split())
    if len(said) > QUOTABLE or len(said) < 2:
        return bool(learn(request, [], bug_cases=[{"ask": ask, "expect": {"no_crash": True}}],
                          source="correction"))
    return bool(learn(request, [], bug_cases=[{"ask": ask, "expect": {"not_contains": said}}],
                      source="correction"))


def as_tasks(limit: int = 3, seed: int | None = None) -> list[dict]:
    """Learned tasks in benchmark shape. Bug-catchers always included; the rest sampled.

    The same sample all day, so two runs on the same afternoon are comparable - a benchmark that picks a
    different set every time measures the dice, not the assistant.
    """
    rows = _load()
    must = [r for r in rows if r.get("bug_cases")]
    rest = [r for r in rows if not r.get("bug_cases")]
    random.Random(seed if seed is not None else int(clock.now() // 86400)).shuffle(rest)
    picked = (must + rest)[:max(0, int(limit))]
    return [{"id": f"learned_{r['id']}", "learned": True, "build": r["request"],
             "cases": (list(r["bug_cases"]) + list(r["cases"]))[:CASES]} for r in picked]


def forget() -> int:
    rows = _load()
    _save([])
    return len(rows)
