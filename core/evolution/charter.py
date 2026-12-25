"""What JARVIS is trying to become, in its own words, derived from its own record.

Everything else in this package is reactive. A skill crashed, so repair it. A request fell through, so
build it. Even the goals module, which looks further back than the others, is only looking for repetition
in failures. Nothing anywhere asked the question that decides what a thing turns into: **what kind of
assistant am I failing to be?**

A charter is a handful of aims, three at a time, each one read off evidence rather than invented:

    what he actually asks about   the themes that keep coming up, counted from real turns
    where it serves him worst     the skills collecting the corrections
    what it has never managed     requests that fell through and were never closed

They do two things, and the second is the one that makes this more than a to-do list.

First, they **reorder the queue**. Maintenance works through proposals; with a charter it works through
the ones that serve an aim first. The loop stops being first-in-first-out and starts having priorities.

Second, they **go into the soul**, so they reach every prompt. An aim is not only a thing to build, it is
a thing to be - and a JARVIS that knows it is trying to get better at his calendar answers calendar
questions differently from one that has no idea what it is for. That is the part that makes this
"deciding what to become" rather than "deciding what to do next".

What it may not do is touch its own rails. An aim can direct effort, raise proposals and change how it
talks. It cannot grant itself a licence, turn a switch on, widen a budget or retire an invariant. The
ambition is unbounded; the rails are not negotiable, and the two are kept in different files on purpose.
"""
from __future__ import annotations

import json
import re

from . import clock, ledger, proposals, service

MAX_AIMS = 3          # at once. A charter with ten aims is a wish list, and a wish list sets no priority
LEAST_TIMES = 3       # a theme must come up this often before it is a theme
DROP_DAYS = 21.0      # an aim that has produced nothing in three weeks is dropped
REVIEW_DAYS = 7.0     # how often the charter is rewritten
TOGETHER = 0.34       # word overlap at which a proposal counts as serving an aim

_WORD = re.compile(r"[a-z0-9]{3,}")
_DULL = frozenset("the and for with that this from you your can could would please jarvis hey what "
                  "whats which who how why does did was were are its has have had get got give show "
                  "tell just now then there here about into onto make made run runs use used thing "
                  "things something anything skill skills work works".split())


def path():
    return ledger.home() / "charter.json"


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
        tmp.write_text(json.dumps(rows[-MAX_AIMS * 4:], indent=1, default=str), encoding="utf-8")
        tmp.replace(path())
    except OSError:
        pass


def words(text: str) -> set[str]:
    return {w for w in _WORD.findall(str(text or "").lower()) if w not in _DULL}


def _overlap(a: set, b: set) -> float:
    return len(a & b) / min(len(a), len(b)) if a and b else 0.0


# ---- reading the evidence -------------------------------------------------------------------------

def themes(now: float | None = None) -> list[dict]:
    """What he keeps asking about, whatever happened to those requests. Grouped by shared words."""
    groups: list[dict] = []
    for row in service.turns(window=service.WINDOW * 2, now=now):
        mine = words(row.get("ask"))
        if len(mine) < 2:
            continue
        for group in groups:
            if _overlap(mine, group["words"]) >= 0.5:
                group["times"] += 1
                narrowed = group["words"] & mine
                if narrowed:
                    group["words"] = narrowed      # what every member shares, never emptied to nothing
                group["asks"].append(str(row.get("ask") or "")[:70])
                group["bad"] += bool(row.get("corrected") or row.get("nothing") or row.get("crashed"))
                break
        else:
            groups.append({"words": mine, "times": 1, "asks": [str(row.get("ask") or "")[:70]],
                           "bad": int(bool(row.get("corrected") or row.get("nothing")
                                           or row.get("crashed")))})
    return [g for g in groups if g["times"] >= LEAST_TIMES and g["words"]]


def candidates(now: float | None = None) -> list[dict]:
    """Aims worth having, best-evidenced first. Each one says what it is and why it is believed."""
    found: list[dict] = []

    for group in themes(now):
        subject = " ".join(sorted(group["words"])[:4])
        trouble = group["bad"] / max(1, group["times"])
        found.append({
            "aim": f"be genuinely good at {subject}",
            "because": (f"you have asked about it {group['times']} time(s) and "
                        + (f"{group['bad']} of those went badly" if group["bad"]
                           else "it is one of the things you come back to")),
            "words": sorted(group["words"]), "weight": group["times"] + group["bad"] * 3,
            "from": "what you ask about", "examples": group["asks"][:3]})

    for row in service.by_skill(now=now)[:2]:
        if not (row["corrected"] or row["crashed"]):
            continue
        found.append({
            "aim": f"stop getting '{row['skill']}' wrong",
            "because": (f"it collected {row['corrected']} correction(s) and {row['crashed']} crash(es) "
                        f"in {row['turns']} runs"),
            "words": sorted(words(row["skill"])), "weight": 4 + row["corrected"] * 3,
            "from": "where I serve you worst", "examples": []})

    never = [r for r in service.turns(window=service.WINDOW * 2, now=now) if r.get("nothing")]
    if len(never) >= LEAST_TIMES:
        shared = set.intersection(*[words(r.get("ask")) for r in never]) if never else set()
        subject = " ".join(sorted(shared)[:4]) or "the things I keep failing to do"
        found.append({
            "aim": f"be able to do {subject} at all",
            "because": f"{len(never)} request(s) fell through with nothing delivered",
            "words": sorted(shared), "weight": 2 + len(never) * 2,
            "from": "what I have never managed", "examples": [str(r.get("ask") or "")[:70]
                                                             for r in never[:3]]})

    found.sort(key=lambda r: -r["weight"])
    return found


# ---- keeping them ---------------------------------------------------------------------------------

def aims() -> list[dict]:
    return [r for r in _load() if r.get("state") == "open"]


def due(now: float | None = None) -> bool:
    now = clock.now() if now is None else float(now)
    last = ledger.read(event="charter", limit=1)
    return not last or (now - float(last[0].get("at") or 0)) >= REVIEW_DAYS * 86400


def review(now: float | None = None) -> dict:
    """Rewrite the charter: drop what went nowhere, keep what is still true, take on what is new.

    Dropping matters as much as adopting. An aim nothing has served for three weeks is either finished
    with or was never real, and either way it is now only noise in the ordering of everything else.
    """
    now = clock.now() if now is None else float(now)
    rows = _load()
    dropped, taken = [], []

    for row in rows:
        if row.get("state") != "open":
            continue
        stale = now - float(row.get("opened") or 0) > DROP_DAYS * 86400
        if stale and not int(row.get("served") or 0):
            row["state"] = "dropped"
            row["settled"] = now
            dropped.append(row["aim"])
            ledger.log("charter_dropped", aim=row["aim"], why="three weeks and nothing served it")

    open_now = [r for r in rows if r.get("state") == "open"]
    for candidate in candidates(now):
        if len(open_now) >= MAX_AIMS:
            break
        mine = set(candidate["words"])
        if any(_overlap(mine, set(r.get("words") or [])) >= 0.5 for r in open_now):
            continue                      # already an aim, under slightly different words
        entry = {"aim": candidate["aim"], "because": candidate["because"], "words": candidate["words"],
                 "from": candidate["from"], "examples": candidate["examples"], "state": "open",
                 "served": 0, "opened": now, "last": now}
        rows.append(entry)
        open_now.append(entry)
        taken.append(entry["aim"])
        ledger.log("charter_aim", aim=entry["aim"], because=entry["because"][:160],
                   source=candidate["from"])
    _save(rows)
    ledger.log("charter", open=len(open_now), taken=len(taken), dropped=len(dropped))
    return {"aims": open_now, "taken": taken, "dropped": dropped}


# ---- what it changes ------------------------------------------------------------------------------

def priority(item: dict) -> int:
    """How much this proposal serves the charter. Higher goes first; 0 means it serves no aim.

    This is the whole mechanical effect of having aims: the queue stops being first-in-first-out. A crash
    is still a crash and gets dealt with, but of two things it could do today it does the one that moves
    it toward what it is trying to become.
    """
    mine = words(f"{item.get('target', '')} {item.get('request', '')} {item.get('why', '')}")
    best = 0
    for aim in aims():
        if _overlap(mine, set(aim.get("words") or [])) >= TOGETHER:
            # An aim nothing has served yet outranks one already under way: the point of having aims is to
            # get each of them started, not to pour everything into whichever one got going first.
            best = max(best, 3 if not int(aim.get("served") or 0) else 2)
    return best


def in_order(pending: list[dict]) -> list[dict]:
    """Proposals, the ones serving an aim first, and otherwise exactly as they came."""
    ranked = list(pending or [])
    ranked.sort(key=lambda item: -priority(item))
    return ranked


def served(item: dict, now: float | None = None) -> None:
    """Note that something was done in an aim's name, so an aim that is working is not dropped."""
    now = clock.now() if now is None else float(now)
    rows = _load()
    mine = words(f"{item.get('target', '')} {item.get('request', '')}")
    touched = False
    for row in rows:
        if row.get("state") == "open" and _overlap(mine, set(row.get("words") or [])) >= TOGETHER:
            row["served"] = int(row.get("served") or 0) + 1
            row["last"] = now
            touched = True
    if touched:
        _save(rows)


def pursue(now: float | None = None) -> list[dict]:
    """Raise something for an aim that nothing in the queue is serving.

    This is the sharp end. Everywhere else the loop answers a thing that happened; here it proposes
    because of a thing it has decided it wants to be, which nobody asked for and no failure prompted.
    Always needs a person, because an aim is an opinion and an opinion should not be able to install
    itself.
    """
    now = clock.now() if now is None else float(now)
    waiting = proposals.pending()
    raised = []
    for aim in aims():
        mine = set(aim.get("words") or [])
        if any(_overlap(words(f"{item.get('target', '')} {item.get('request', '')}"), mine) >= TOGETHER
               for item in waiting):
            continue                      # something in the queue already serves it
        if int(aim.get("served") or 0):
            continue                      # it has had something done for it; let that land first
        raised.append(proposals.propose(
            "aim", aim["aim"], f"nothing I am doing serves this, and {aim['because']}",
            evidence=list(aim.get("examples") or [])[:3], needs_person=True,
            request=f"something that would make this true: {aim['aim']}", now=now))
    return raised


def sentence() -> str:
    """The charter as JARVIS would say it, for the soul block. "" when there is nothing to say."""
    rows = aims()
    if not rows:
        return ""
    lines = ["What you are currently trying to become better at. These are your own conclusions, drawn "
             "from how he actually uses you - not instructions he gave you:"]
    for row in rows:
        lines.append(f"- {row['aim']} ({row['because']})")
    lines.append("Let this shape what you put effort into and how carefully you answer in these areas. It "
                 "does not license you to do anything you are otherwise not allowed to do.")
    return "\n".join(lines)


def forget() -> int:
    rows = _load()
    _save([])
    return len(rows)
