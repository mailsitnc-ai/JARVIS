"""Capabilities nobody asked for in words, but your use of JARVIS asked for anyway.

Until now the rule was strict and it was the right rule to start with: build only what you asked for and
did not get. It is the reason there are not fourteen skills in /skills that nobody wanted. But it is also
a ceiling, and a low one - it means JARVIS can only ever close gaps you were already annoyed by, and
never notice that you do the same three things in a row every Monday morning.

This lifts the ceiling without lifting the discipline. An idea here is never invented out of nothing; it
is read off the record of what you actually did, and it has to clear a bar before it is even mentioned:

    a chain      the same skills, in the same order, inside a few minutes, on several different days.
                 "You run `calendar` then `imessage` every time. One thing could do both."
    a habit      the same kind of request, answered by the model every time because no skill matches.
                 "You ask this a lot and it costs a model call each time."

The bar is `TIMES` occurrences spread over `SPREAD_DAYS` separate days. Both halves matter: four times in
one afternoon is a task you were doing, not a habit you have, and a loop that cannot tell those apart is
exactly the loop that fills your skills folder with junk.

Inventing is off until it is switched on (`jarvis evolution inventing on`), and when it is off these still
surface as suggestions for you rather than being swallowed. A thing JARVIS noticed about how you work is
worth saying out loud even when it is not allowed to act on it.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from . import clock, ledger, proposals, service

TIMES = 4            # occurrences before a pattern is a pattern
SPREAD_DAYS = 3      # ... on at least this many separate days
CHAIN_GAP = 420.0    # seconds between two turns for them to be one piece of work
SHARE = 0.5          # ... and how often that is what follows, rather than one of many things that do
WINDOW = 30.0        # days of history read
TOGETHER = 0.6       # word overlap at which two requests are the same habit
KEEP = 40            # ideas remembered

_WORD = re.compile(r"[a-z0-9]{3,}")
# Words that say nothing about what was wanted. Much shorter than the goals list on purpose: this reads
# real requests, where "time" and "file" are the subject rather than noise.
_DULL = frozenset("the and for with that this from you your can could would please jarvis hey "
                  "what whats which who how why does did was were are its has have had get got "
                  "give show tell just now then there here about into onto".split())


def path() -> Path:
    return ledger.home() / "ideas.json"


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


def words(text: str) -> set[str]:
    return {w for w in _WORD.findall(str(text or "").lower()) if w not in _DULL}


def _days(stamps: list[float]) -> int:
    return len({int(float(s) // 86400) for s in stamps})


# ---- reading the patterns off what actually happened ---------------------------------------------

def chains(window: float = WINDOW, now: float | None = None) -> list[dict]:
    """Pairs of skills you keep running back to back, which one skill could do in a step."""
    rows = sorted(service.turns(window, now), key=lambda r: float(r.get("at") or 0))
    found: dict[tuple, dict] = {}
    follows: dict[str, int] = {}
    for first, second in zip(rows, rows[1:]):
        a, b = str(first.get("skill") or ""), str(second.get("skill") or "")
        if not a or not b or a == b:
            continue
        if float(second.get("at") or 0) - float(first.get("at") or 0) > CHAIN_GAP:
            continue
        follows[a] = follows.get(a, 0) + 1
        slot = found.setdefault((a, b), {"kind": "chain", "pair": (a, b), "times": 0, "at": [],
                                        "asks": []})
        slot["times"] += 1
        slot["at"].append(float(second.get("at") or 0))
        for ask in (first.get("ask"), second.get("ask")):
            if ask and ask not in slot["asks"]:
                slot["asks"].append(str(ask)[:80])
    out = []
    for slot in found.values():
        if slot["times"] < TIMES or _days(slot["at"]) < SPREAD_DAYS:
            continue
        a, b = slot["pair"]
        # It has to be what usually follows, not merely something that often does. Four skills used
        # through the day will produce every ordered pair of themselves several times a week by pure
        # coincidence, and a bar that only counts occurrences cannot tell that apart from a habit.
        if slot["times"] / max(1, follows.get(a, 0)) < SHARE:
            continue
        out.append({**slot, "days": _days(slot["at"]),
                    "subject": f"{a} then {b}",
                    "request": (f"do in one step what I currently do by running '{a}' and then "
                                f"'{b}' - for example: " + "; ".join(slot["asks"][:3])),
                    "why": (f"you ran '{a}' and then '{b}' within a few minutes {slot['times']} times "
                            f"on {_days(slot['at'])} different days - "
                            f"{slot['times'] / max(1, follows.get(a, 0)):.0%} of what follows '{a}'")})
    out.sort(key=lambda r: -r["times"])
    return out


def habits(window: float = WINDOW, now: float | None = None) -> list[dict]:
    """Requests the model answers from scratch every time, often enough that a skill would be better."""
    rows = [r for r in service.turns(window, now)
            if not r.get("skill") and not r.get("nothing") and str(r.get("ask") or "").strip()]
    groups: list[dict] = []
    for row in rows:
        mine = words(row.get("ask"))
        if len(mine) < 2:
            continue                    # one word is not a request, it is an utterance
        for group in groups:
            shared = len(mine & group["words"])
            if shared and shared / min(len(mine), len(group["words"])) >= TOGETHER:
                group["times"] += 1
                group["at"].append(float(row.get("at") or 0))
                group["words"] &= mine   # the words every member has in common, not the union
                if row.get("ask") not in group["asks"]:
                    group["asks"].append(str(row["ask"])[:80])
                break
        else:
            groups.append({"kind": "habit", "times": 1, "at": [float(row.get("at") or 0)],
                           "words": mine, "asks": [str(row["ask"])[:80]]})
    out = []
    for group in groups:
        if group["times"] < TIMES or _days(group["at"]) < SPREAD_DAYS or not group["words"]:
            continue
        subject = " ".join(sorted(group["words"])[:4])
        out.append({**group, "words": sorted(group["words"]), "days": _days(group["at"]),
                    "subject": subject,
                    "request": (f"handle requests like these without needing the model every time: "
                                + "; ".join(group["asks"][:3])),
                    "why": (f"you have asked something like this {group['times']} times on "
                            f"{_days(group['at'])} different days and no skill handles it")})
    out.sort(key=lambda r: -r["times"])
    return out


def found(window: float = WINDOW, now: float | None = None) -> list[dict]:
    return chains(window, now) + habits(window, now)


# ---- keeping them, and raising them ---------------------------------------------------------------

def refresh(now: float | None = None) -> list[dict]:
    """Notice what your use of JARVIS implies, and propose the ones that clear the bar.

    An idea is proposed once. Afterwards it is remembered - including after you reject it - because the
    pattern that produced it will still be there next week, and a loop that asks again every Monday is a
    loop that gets switched off.
    """
    from . import trust

    now = clock.now() if now is None else float(now)
    rows = _load()
    seen = {str(r.get("subject")) for r in rows}
    fresh = []
    for idea in found(now=now):
        if idea["subject"] in seen:
            for row in rows:
                if row.get("subject") == idea["subject"]:
                    row["times"], row["last"] = idea["times"], now
            continue
        entry = {"subject": idea["subject"], "kind": idea["kind"], "times": idea["times"],
                 "days": idea["days"], "request": idea["request"], "why": idea["why"],
                 "noticed": now, "last": now}
        rows.append(entry)
        fresh.append(entry)
        ledger.log("idea", kind=idea["kind"], subject=idea["subject"], times=idea["times"],
                   days=idea["days"])
        proposals.propose("invent", idea["subject"], idea["why"],
                          evidence=list(idea.get("asks") or [])[:3],
                          needs_person=not trust.inventing_allowed(),
                          request=idea["request"], now=now)
    _save(rows)
    return fresh


def remembered() -> list[dict]:
    return _load()


def forget() -> int:
    rows = _load()
    _save([])
    return len(rows)
