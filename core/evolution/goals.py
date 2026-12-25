"""What keeps going wrong, rather than what went wrong this morning.

Maintenance works one failure at a time: a skill crashed, repair it. That is the right response the
first time and the wrong response the fourth, because a thing that has been repaired three times and
still fails does not need a fourth repair - it needs a different idea, and eventually it needs you.

A goal is a weakness that has outlived the attempts to fix it. They are found by looking for repetition
in what the loop has already written down - proposals raised again and again, repairs that were kept but
marked ineffective, benchmark tasks that keep failing - and then pursued up a ladder with a top:

    repair it         maintenance has usually tried this already
    build it again    from scratch, ignoring the existing source, which is sometimes the only way out
                      of a design that was wrong from the first draft
    change myself     when repairing and rebuilding have both failed, the thing that is wrong is often
                      not the skill. It is the routing that keeps sending you to it, or the forge that
                      keeps writing the same bad draft - and those live in JARVIS's own source. This rung
                      is the only place in the loop that can reach them, it is behind its own switch, and
                      it is reached only after the two cheaper answers have genuinely been tried.
    ask               after that, it stops and says so. A loop that never gives up is a loop that
                      spends your afternoon rewriting the same broken file.

The ladder having a top is the point. Everything else here is bookkeeping.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from . import clock, ledger, proposals

TRIES = 3            # attempts up the ladder before it stops and asks
REPEATS = 3          # times something must recur before it is a goal rather than an incident
LOOKBACK = 20        # benchmark runs to read back
TOGETHER = 0.5       # keyword overlap at which two needs are the same weakness
_WORD = re.compile(r"[a-z0-9]{3,}")
_DULL = frozenset("the and for with that this from skill skills jarvis thing things run runs "
                  "time times make made build built fix fixed repair repaired it its".split())

LADDER = ("repair", "rebuild", "patch", "ask")


def path() -> Path:
    return ledger.home() / "goals.json"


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
        tmp.write_text(json.dumps(rows[-40:], indent=1, default=str), encoding="utf-8")
        tmp.replace(path())
    except OSError:
        pass


def words(text: str) -> set[str]:
    return {w for w in _WORD.findall(str(text or "").lower()) if w not in _DULL}


def _overlap(a: set, b: set) -> float:
    return len(a & b) / min(len(a), len(b)) if a and b else 0.0


# ---- finding what keeps going wrong --------------------------------------------------------------

def from_proposals() -> list[dict]:
    """Things proposed over and over, or fixed and then broken again."""
    found: dict[str, dict] = {}
    for row in proposals._load():
        target = str(row.get("target") or "")
        if not target:
            continue
        times = int(row.get("seen") or 1)
        if row.get("state") in ("failed", "stale"):
            times += 1
        if row.get("state") == "applied":
            times = max(0, times - 1)      # it was dealt with; only repetition after that counts
        if times < 1:
            continue
        slot = found.setdefault(target, {"subject": target, "times": 0, "why": [], "kind": row.get("kind")})
        slot["times"] += times
        if row.get("why"):
            slot["why"].append(str(row["why"])[:120])
    return [row for row in found.values() if row["times"] >= REPEATS]


def from_benchmark(lookback: int = LOOKBACK) -> list[dict]:
    """Benchmark tasks that keep coming back short - the forge's own blind spots."""
    misses: dict[str, int] = {}
    seen = 0
    for entry in ledger.read(event="benchmark", limit=lookback):
        seen += 1
        for row in entry.get("rows") or []:
            total = int(row.get("total") or 0)
            if total and int(row.get("passed") or 0) < total:
                misses[str(row.get("task"))] = misses.get(str(row.get("task")), 0) + 1
    if seen < 2:
        return []                       # one bad run is a run, not a pattern
    return [{"subject": f"benchmark task '{task}'", "times": count, "kind": "benchmark",
             "why": [f"failed in {count} of the last {seen} benchmark runs"]}
            for task, count in misses.items() if count >= min(REPEATS, seen)]


def needs() -> list[dict]:
    return from_proposals() + from_benchmark()


def cluster(found: list[dict]) -> list[dict]:
    """Group needs that are really the same weakness. Biggest first."""
    groups: list[dict] = []
    for item in found:
        mine = words(item["subject"] + " " + " ".join(item.get("why") or []))
        for group in groups:
            if _overlap(mine, group["words"]) >= TOGETHER:
                group["subjects"].append(item["subject"])
                group["times"] += item["times"]
                group["words"] |= mine
                group["why"] += list(item.get("why") or [])
                break
        else:
            groups.append({"subjects": [item["subject"]], "times": item["times"], "words": mine,
                           "why": list(item.get("why") or []), "kind": item.get("kind")})
    groups.sort(key=lambda g: -g["times"])
    return groups


# ---- keeping them --------------------------------------------------------------------------------

def refresh(now: float | None = None) -> list[dict]:
    """Turn what keeps going wrong into goals, without duplicating ones already open."""
    now = clock.now() if now is None else float(now)
    rows = _load()
    for group in cluster(needs()):
        title = group["subjects"][0]
        mine = group["words"]
        existing = next((r for r in rows if r.get("state") in ("open", "asking")
                         and _overlap(set(r.get("words") or []), mine) >= TOGETHER), None)
        if existing:
            existing["times"] = group["times"]
            existing["why"] = group["why"][-4:]
            existing["last"] = now
            continue
        rows.append({"id": f"g{int(now)}{len(rows)}", "title": title, "subjects": group["subjects"],
                     "words": sorted(mine), "times": group["times"], "why": group["why"][-4:],
                     "kind": group.get("kind"), "state": "open", "step": 0, "tries": 0,
                     "opened": now, "last": now})
        ledger.log("goal_opened", ref=rows[-1]["id"], title=title, times=group["times"])
    _save(rows)
    return [r for r in rows if r.get("state") == "open"]


def open_goals() -> list[dict]:
    return [r for r in _load() if r.get("state") == "open"]


def settle(goal_id: str, state: str, why: str = "") -> dict | None:
    rows = _load()
    for row in rows:
        if row.get("id") == goal_id:
            row["state"] = state
            row["why_settled"] = str(why)[:200]
            row["settled"] = clock.now()
            _save(rows)
            ledger.log("goal_" + state, ref=goal_id, title=row.get("title"), why=why[:160])
            return row
    return None


def next_step(goal: dict) -> str:
    """Where this goal is on the ladder."""
    step = int(goal.get("step") or 0)
    return LADDER[min(step, len(LADDER) - 1)]


def pursue(hands, budget: int = 1, now: float | None = None) -> list[str]:
    """Take one step on the most pressing goals. Returns what happened, in sentences."""
    now = clock.now() if now is None else float(now)
    said: list[str] = []
    rows = _load()
    spent = 0
    for goal in sorted([r for r in rows if r.get("state") == "open"], key=lambda r: -r["times"]):
        if spent >= max(0, int(budget)):
            break
        step = next_step(goal)
        subject = goal["subjects"][0]
        if int(goal.get("tries") or 0) >= TRIES or step == "ask":
            proposals.propose("investigate", subject,
                              f"this keeps coming back and {goal.get('tries', 0)} attempt(s) haven't "
                              f"fixed it",
                              evidence=goal.get("why") or [], needs_person=True, now=now)
            goal["state"] = "asking"
            said.append(f"'{subject}' keeps coming back and I've run out of ideas - it's in the list for you.")
            ledger.log("goal_asking", ref=goal["id"], title=goal.get("title"))
        elif step == "patch":
            # Two attempts at the skill have not fixed it, so propose changing the part of JARVIS that
            # keeps producing it. Never applied here: this only ever raises a proposal, and whether it
            # can apply itself is trust's answer, not a goal's.
            proposals.propose("patch", subject,
                              f"repairing and rebuilding it have both failed, so the problem is "
                              f"probably in my own code rather than in '{subject}'",
                              evidence=goal.get("why") or [],
                              needs_person=not _patching_allowed(), now=now)
            goal["tries"] = int(goal.get("tries") or 0) + 1
            goal["step"] = int(goal.get("step") or 0) + 1
            said.append(f"'{subject}' has survived a repair and a rebuild - queued a change to my own "
                        f"source instead.")
            ledger.log("goal_step", ref=goal["id"], step="patch")
        elif step == "rebuild":
            ok, name, detail = _rebuild(hands, subject)
            goal["tries"] = int(goal.get("tries") or 0) + 1
            goal["step"] = int(goal.get("step") or 0) + 1
            said.append(f"Rebuilt '{subject}' from scratch rather than patching it again."
                        if ok else f"Tried to rebuild '{subject}' and couldn't: {detail}")
            ledger.log("goal_step", ref=goal["id"], step="rebuild", ok=ok, detail=detail[:160])
        else:
            proposals.propose("repair", subject, f"it keeps failing ({goal['times']} times noted)",
                              evidence=goal.get("why") or [], now=now)
            goal["tries"] = int(goal.get("tries") or 0) + 1
            goal["step"] = int(goal.get("step") or 0) + 1
            said.append(f"'{subject}' keeps failing - queued a repair.")
        goal["last"] = now
        spent += 1
    _save(rows)
    return said


def _rebuild(hands, subject: str) -> tuple[bool, str, str]:
    """Build it again from nothing. The existing source is retired first, so the forge cannot be
    anchored by a design that was wrong from the first draft."""
    try:
        request = hands.request_for(subject) if hasattr(hands, "request_for") else subject
        hands.retire(subject)
        return hands.build(request)
    except Exception as exc:
        return False, "", f"{type(exc).__name__}: {exc}"


def _patching_allowed() -> bool:
    try:
        from . import trust

        return trust.patches_allowed()
    except Exception:
        return False
