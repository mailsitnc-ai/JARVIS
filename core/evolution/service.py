"""Was JARVIS any good today? - the only question the rest of this package could not ask.

The benchmark measures the forge: given a request, can it write a correct skill? That is worth knowing
and it is not the same question as whether JARVIS was useful. A forge that scores 1.00 and an assistant
that keeps answering the wrong thing are perfectly compatible, and for most of this loop's life the only
gradient available to climb was the one that did not matter.

So this counts four things that happen on real turns, all of them already visible without asking a model
anything:

    you corrected it      the strongest signal there is. You are never wrong about what you wanted.
    nothing was delivered  the request fell through to "I couldn't build that".
    a skill crashed       unambiguous, and always the machine's fault.
    you asked again       the same request inside half an hour. Softest of the four, because sometimes
                          the answer was fine and you just wanted it twice.

One number comes out, between 0 and 1, where 1 is a day on which nothing went wrong. It is compared
against a rolling mean of recent readings the same way the benchmark is, and for the same reason.

The part that matters most is the refusal. Under `LEAST_TURNS` turns in the window, a reading reports
`enough: False` and nothing is allowed to act on it. A measure that will happily tell you the assistant
improved by 0.08 on the strength of eleven turns is worse than no measure at all, because it looks like
evidence.
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from pathlib import Path

from . import clock

KEEP = 800             # turns remembered
DAYS = 45.0            # and nothing older than this
WINDOW = 14.0          # days one reading covers
LEAST_TURNS = 40       # below this, a reading refuses to make a claim
REPEAT_WITHIN = 1800.0  # seconds: the same request again inside half an hour is a repeat
HISTORY = 5            # readings the baseline is the mean of
NOISE = 0.04           # how far a reading may fall before it means something
QUIET_DROP = 0.55      # use falling to this share of the fortnight before is disengagement
LEAST_DAYS = 4         # ... measured over at least this many active days, so a holiday is not a verdict
GONE_QUIET = 0.3       # a skill down to this share of its old use while everything else stayed busy
STILL_BUSY = 0.75      # ... and "everything else stayed busy" means at least this much of its old rate

# What each kind of bad turn costs the score. A correction is the full price because it is the one
# signal that cannot be mistaken; a repeat is cheap because it is often innocent.
COST = {"corrected": 1.0, "crashed": 0.8, "nothing": 0.7, "repeat": 0.4}

# Routes that mean nothing was delivered. Kept in step with triggers.NOTHING_DELIVERED.
NOTHING_DELIVERED = ("evolution-failed", "no-skill")

# When this process started, on the real clock. A patch to JARVIS's own source only takes effect on the
# next restart, so judging one needs to know whether the restart has happened - and that question has
# to be asked of real time even while the soak is fast-forwarding through simulated weeks.
STARTED = time.time()

_WORD = re.compile(r"[a-z0-9]+")


def path() -> Path:
    from .ledger import home

    return home() / "service.json"


def baseline_path() -> Path:
    from .ledger import home

    return home() / "service_baseline.json"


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
        # No indent, deliberately. `indent` makes json fall back from the C encoder to the Python one,
        # and this is written once per turn over up to KEEP rows - it measured 15ms a reply, which is a
        # tax on every single thing you ask. Nothing reads this file by eye; `jarvis evolution service`
        # renders it.
        tmp.write_text(json.dumps(rows[-KEEP:], default=str), encoding="utf-8")
        tmp.replace(path())
    except OSError:
        pass


def fingerprint(text: str) -> str:
    """A request's identity for "did you just ask me that?".

    The sorted set of its words, so word order and punctuation do not matter but the numbers do -
    "convert 4 to roman" and "convert 5 to roman" are two requests, not one asked twice.
    """
    words = sorted(set(_WORD.findall(str(text or "").lower())))
    return hashlib.sha1(" ".join(words).encode()).hexdigest()[:10] if words else ""


# ---- watching ------------------------------------------------------------------------------------

def watch(request: str, answer: str, *, skill: str = "", route: str = "", crashed: bool = False,
          now: float | None = None) -> dict:
    """Write down one turn. Never raises - this runs on every reply.

    The turn is recorded as it happens; whether it was any good is partly decided by what you say next,
    which is why `corrected` is filled in later by correct_last().
    """
    now = clock.now() if now is None else float(now)
    rows = _load()
    mark = fingerprint(request)
    again = bool(mark) and any(r.get("fp") == mark and now - float(r.get("at") or 0) <= REPEAT_WITHIN
                               for r in rows[-20:])
    entry = {"at": now, "fp": mark, "ask": str(request or "")[:90], "skill": str(skill or ""),
             "route": str(route or ""), "nothing": route in NOTHING_DELIVERED,
             "crashed": bool(crashed), "repeat": again, "corrected": False}
    rows.append(entry)
    _save(rows)
    return entry


def correct_last(now: float | None = None) -> dict | None:
    """You just told it the last answer was wrong. Mark the turn that earned that.

    Only ever the turn immediately before, and only ever once. Walking further back to find something
    not yet marked would let a second "no, still wrong" blame an unrelated answer from this morning, and
    marking the same turn twice would charge one bad answer to the score twice over.

    Returns the turn marked, so the caller can attribute the correction to whatever answered it.
    """
    now = clock.now() if now is None else float(now)
    rows = _load()
    if len(rows) < 2:
        return None                 # the correction is the only turn there is; nothing to attribute it to
    row = rows[-2]
    if row.get("corrected"):
        return row                  # already charged for; saying it twice does not make it twice as bad
    row["corrected"] = True
    row["corrected_at"] = now
    _save(rows)
    return row


def turns(window: float = WINDOW, now: float | None = None) -> list[dict]:
    now = clock.now() if now is None else float(now)
    since = now - window * 86400
    return [r for r in _load() if float(r.get("at") or 0) >= since]


def prune(now: float | None = None) -> int:
    now = clock.now() if now is None else float(now)
    rows = _load()
    kept = [r for r in rows if now - float(r.get("at") or 0) <= DAYS * 86400][-KEEP:]
    if len(kept) != len(rows):
        _save(kept)
    return len(rows) - len(kept)


def forget() -> int:
    rows = _load()
    _save([])
    try:
        baseline_path().unlink()
    except OSError:
        pass
    return len(rows)


# ---- the reading ---------------------------------------------------------------------------------

def reading(window: float = WINDOW, now: float | None = None) -> dict:
    """How well it has served you lately. `enough` is whether that number may be believed."""
    recent = turns(window, now)
    total = len(recent)
    if not total:
        return {"turns": 0, "enough": False, "score": None, "rates": {}, "counts": {},
                "why": "nothing has been asked yet"}
    counts = {name: sum(1 for r in recent if r.get(name)) for name in COST}
    rates = {name: counts[name] / total for name in counts}
    penalty = sum(COST[name] * rates[name] for name in COST)
    score = round(max(0.0, min(1.0, 1.0 - penalty)), 4)
    enough = total >= LEAST_TURNS
    # Reported, never charged. A turn where a skill ran and you then corrected it is the closest thing
    # there is to "it sent me to the wrong place" - but the correction has already been paid for once,
    # and charging the same bad turn twice under two names would make the score a worse measure while
    # looking like a more detailed one. This is here to say where to look, not to move the number.
    ran_a_skill = sum(1 for r in recent if r.get("skill"))
    misrouted = sum(1 for r in recent if r.get("skill") and r.get("corrected"))
    # A score is suspect when it was earned by not being used. It is not adjusted - adjusting it would be
    # inventing a number - it is marked, and a marked reading never becomes the bar for anything.
    use = engagement(window, now)
    suspect = bool(use["fell"])
    return {"turns": total, "enough": enough, "score": score, "rates": rates, "counts": counts,
            "window": window, "misrouted": misrouted,
            "suspect": suspect, "suspect_why": use["why"] if suspect else "", "use": use,
            "misroute_rate": round(misrouted / ran_a_skill, 4) if ran_a_skill else 0.0,
            "by_skill_turns": ran_a_skill,
            "why": (f"{total} turns in {window:.0f} days" if enough else
                    f"only {total} turns in {window:.0f} days - too few to claim anything "
                    f"({LEAST_TURNS} needed)")}


# ---- is it even being used? ----------------------------------------------------------------------

def active_days(window: float = WINDOW, now: float | None = None) -> int:
    """Days in the window on which anything at all was asked. The denominator for a rate.

    Days, not hours: the question is whether he came back, and three turns on each of nine days is a
    habit while twenty-seven on one afternoon is an errand.
    """
    return len({int(float(r.get("at") or 0) // 86400) for r in turns(window, now)})


def rate(window: float = WINDOW, now: float | None = None) -> float:
    """Turns per active day."""
    days = active_days(window, now)
    return (len(turns(window, now)) / days) if days else 0.0


def engagement(window: float = WINDOW, now: float | None = None) -> dict:
    """This fortnight's use against the one before it. (rates, whether it fell, and why in words)"""
    now = clock.now() if now is None else float(now)
    recent = turns(window, now)
    earlier = [r for r in _load()
               if now - 2 * window * 86400 <= float(r.get("at") or 0) < now - window * 86400]
    before_days = len({int(float(r.get("at") or 0) // 86400) for r in earlier})
    now_rate = rate(window, now)
    before_rate = (len(earlier) / before_days) if before_days else 0.0
    thin = active_days(window, now) < LEAST_DAYS or before_days < LEAST_DAYS
    fell = bool(not thin and before_rate and now_rate < before_rate * QUIET_DROP)
    if thin:
        why = "not enough days either side to compare how much it is being used"
    elif fell:
        why = (f"you are asking about {now_rate:.1f} things a day, down from {before_rate:.1f} - a clean "
               f"score over a fortnight nobody used is not a good fortnight")
    else:
        why = f"{now_rate:.1f} things a day, against {before_rate:.1f} the fortnight before"
    return {"now": round(now_rate, 2), "before": round(before_rate, 2), "fell": fell,
            "comparable": not thin, "why": why}


def abandoned(window: float = WINDOW, now: float | None = None) -> list[dict]:
    """Skills that went quiet while JARVIS as a whole stayed busy.

    This is the signal that silence was hiding. A skill nobody runs any more is either finished with or
    bad, and the difference between those two is not knowable from here - but the difference between "he
    stopped using JARVIS" and "he stopped using THIS" is, and only the second is a verdict on the skill.
    """
    now = clock.now() if now is None else float(now)
    recent = turns(window, now)
    earlier = [r for r in _load()
               if now - 2 * window * 86400 <= float(r.get("at") or 0) < now - window * 86400]
    if not earlier or len(recent) < LEAST_TURNS:
        return []
    out = []
    for name in {str(r.get("skill") or "") for r in earlier if r.get("skill")}:
        was = sum(1 for r in earlier if r.get("skill") == name)
        is_now = sum(1 for r in recent if r.get("skill") == name)
        if was < 3 or is_now > was * GONE_QUIET:
            continue
        # "Everything else held up" has to mean everything EXCEPT this one. Comparing against TOTAL use
        # was circular: a skill that was a third of what he did drags the total down by a third when it
        # stops, and then its own disappearance becomes the reason it is excused.
        others_was = len(earlier) - was
        others_now = len(recent) - is_now
        if not others_was or others_now < others_was * STILL_BUSY:
            continue                    # he is quieter in general; that is about him, not about a skill
        out.append({"skill": name, "was": was, "now": is_now,
                    "why": (f"you used '{name}' {was} time(s) the fortnight before last and {is_now} "
                            f"since, while everything else held up")})
    out.sort(key=lambda r: -r["was"])
    return out


def by_skill(window: float = WINDOW, now: float | None = None, least: int = 3) -> list[dict]:
    """Which skills the trouble is actually coming from, worst first.

    This is what makes the reading actionable rather than merely true: a score that fell is a fact, and
    "it fell and `water_tracker` collected nine of the eleven corrections" is a thing to do.
    """
    tally: dict[str, dict] = {}
    for row in turns(window, now):
        name = str(row.get("skill") or "")
        if not name:
            continue
        slot = tally.setdefault(name, {"skill": name, "turns": 0, "corrected": 0, "crashed": 0,
                                       "repeat": 0})
        slot["turns"] += 1
        for field in ("corrected", "crashed", "repeat"):
            if row.get(field):
                slot[field] += 1
    rows = []
    for slot in tally.values():
        if slot["turns"] < max(1, int(least)):
            continue
        bad = slot["corrected"] * COST["corrected"] + slot["crashed"] * COST["crashed"]
        slot["trouble"] = round(min(1.0, bad / slot["turns"]), 3)
        rows.append(slot)
    rows.sort(key=lambda r: (-r["trouble"], -r["corrected"]))
    return rows


def worst_asks(window: float = WINDOW, now: float | None = None, limit: int = 5) -> list[str]:
    """The requests you had to correct - the raw material for a repair that knows what it is fixing."""
    return [str(r.get("ask") or "") for r in reversed(turns(window, now))
            if r.get("corrected") and r.get("ask")][:max(1, int(limit))]


# ---- the baseline, and whether it has fallen ------------------------------------------------------

def load_baseline() -> dict | None:
    try:
        data = json.loads(baseline_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and data.get("score") is not None else None


def save_reading(result: dict | None = None, now: float | None = None) -> bool:
    """Fold today's reading into the baseline. A reading nobody may believe is not folded in."""
    now = clock.now() if now is None else float(now)
    result = reading(now=now) if result is None else result
    if not result.get("enough") or result.get("score") is None:
        return False
    if result.get("suspect"):
        from . import ledger

        ledger.log("service_suspect", score=result["score"], turns=result["turns"],
                   why=result.get("suspect_why", "")[:200])
        return False
    old = load_baseline() or {}
    history = (list(old.get("history") or []) + [result["score"]])[-HISTORY:]
    out = {"score": round(sum(history) / len(history), 4), "history": history,
           "latest": result["score"], "turns": result["turns"], "at": now}
    try:
        baseline_path().parent.mkdir(parents=True, exist_ok=True)
        tmp = baseline_path().with_suffix(".tmp")
        tmp.write_text(json.dumps(out, indent=1, default=str), encoding="utf-8")
        tmp.replace(baseline_path())
    except OSError:
        return False
    from . import ledger

    ledger.log("service", score=result["score"], baseline=out["score"], turns=result["turns"],
               counts=result["counts"])
    return True


def accept(new: dict, baseline: dict | None, tolerance: float = NOISE) -> tuple[bool, str]:
    """Has the service fallen far enough to mean something? (verdict, why)"""
    if not new.get("enough") or new.get("score") is None:
        return True, new.get("why") or "not enough turns to judge"
    if new.get("suspect"):
        # It did not fall, and that is not the same as it being fine. Saying "held" here would be the
        # measure congratulating itself on being ignored.
        return True, f"the score held, but {new.get('suspect_why') or 'it is being used much less'}"
    if baseline is None:
        return True, "no service baseline yet - nothing to be worse than"
    if new["score"] + tolerance < baseline["score"]:
        return False, (f"how well it served you fell from {baseline['score']:.2f} to "
                       f"{new['score']:.2f} over the last {new['turns']} turns")
    return True, f"service held at {new['score']:.2f} (was {baseline['score']:.2f})"


# ---- the whole machine's health, in the shape probation understands ------------------------------

def system_health(since: float = 0.0, now: float | None = None) -> dict:
    """JARVIS as a single thing, scored like one skill, so probation can judge a change to its source.

    `trouble` is 1 - score, which is the same scale telemetry uses, so nothing in probation needs to
    know whether it is watching a skill or the whole assistant.
    """
    now = clock.now() if now is None else float(now)
    recent = [r for r in _load() if float(r.get("at") or 0) >= float(since)]
    if not recent:
        return {"skill": "<jarvis>", "runs": 0, "crashes": 0, "errors": 0, "trouble": 0.0}
    counts = {name: sum(1 for r in recent if r.get(name)) for name in COST}
    penalty = sum(COST[name] * counts[name] / len(recent) for name in COST)
    return {"skill": "<jarvis>", "runs": len(recent), "crashes": counts["crashed"],
            "errors": counts["corrected"] + counts["nothing"],
            "trouble": round(max(0.0, min(1.0, penalty)), 3)}


def health_after_patch(patched_at: float, now: float | None = None) -> dict:
    """How it has been since a patch to its own source went in - or nothing, if it is not running yet.

    A core patch is written to disk by a process that goes on running the old code from memory, so turns
    taken between the patch and the next restart say nothing about the patch. Reporting no runs is what
    makes probation wait instead of acquitting a change that was never tried.
    """
    if STARTED < float(patched_at or 0):
        return {"skill": "<jarvis>", "runs": 0, "crashes": 0, "errors": 0, "trouble": 0.0,
                "note": "not restarted since the patch - nothing to judge yet"}
    return system_health(since=STARTED, now=now)
