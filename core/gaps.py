"""What JARVIS has been asked for and couldn't do - so it can go and fix that on its own.

Self-reflection used to be repair only: find the evolved skill that crashes most and rewrite it. Useful,
but it can only ever tidy up what already exists. It never notices the other kind of failure - the times
he asked for something and was told "I couldn't build that capability yet", which is the one kind of
failure that actually tells you what JARVIS is *for* and isn't.

Every one of those is already on disk: the memory store records a route with each interaction, and
"evolution-failed" / "no-skill" are exactly the two that mean nothing was delivered. This module reads them
back, groups the ones that are really the same request in different words, and says which gap is worth a
second attempt - the one he has hit most, and most recently.

Nothing here invents a capability. A gap has to have been asked for, out loud, by him, to count. That is
the whole point: a model left to imagine what it might need writes fourteen skills nobody wanted.

Attempts are remembered, so a request that genuinely cannot be built is tried a couple of times and then
left alone rather than burning a model call every six hours forever.
"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

from memory.learning import keywords

MISSED = ("evolution-failed", "no-skill")   # routes that mean he asked and got nothing
WITHIN = 21 * 86400.0        # how far back a miss still counts
TOGETHER = 0.5               # keyword overlap at which two phrasings are the same wish
ATTEMPTS = 2                 # how many times one gap is worth trying before it is left alone
COOL_OFF = 20 * 3600.0       # and never twice in the same day
_STAMP = re.compile(r"^(\d{4}-\d{2}-\d{2})T(\d{2}):(\d{2}):(\d{2})$")


def _when(entry: dict) -> float:
    """The memory store writes an ISO stamp, not epoch seconds."""
    match = _STAMP.match(str(entry.get("ts") or ""))
    if not match:
        return 0.0
    try:
        return time.mktime(time.strptime(str(entry.get("ts")), "%Y-%m-%dT%H:%M:%S"))
    except (ValueError, OverflowError):
        return 0.0


def misses(interactions: list[dict], now: float | None = None, handled=None) -> list[dict]:
    """The requests that were asked and not delivered, oldest first.

    `handled(text) -> bool` says whether that request would work *today*. Plenty of old misses are no
    longer missing: the skill was built since, or evolution was switched off that afternoon, or a trigger
    has widened. Rebuilding those would hand JARVIS a second skill for something it already does, which
    is how a self-improving system ends up with four calculators.
    """
    now = time.time() if now is None else float(now)
    out = []
    for entry in interactions or []:
        if str(entry.get("route") or "") not in MISSED:
            continue
        asked = str(entry.get("request") or "").strip()
        if not asked:
            continue
        at = _when(entry)
        if at and now - at > WITHIN:
            continue
        if handled is not None:
            try:
                if handled(asked):
                    continue
            except Exception:
                pass
        out.append({"asked": asked, "at": at, "words": set(keywords(asked))})
    return out


def _overlap(one: set, two: set) -> float:
    if not one or not two:
        return 0.0
    return len(one & two) / min(len(one), len(two))


def cluster(found: list[dict]) -> list[dict]:
    """Group the phrasings that are the same wish. Biggest group first, then most recent."""
    groups: list[dict] = []
    for item in found:
        for group in groups:
            if _overlap(item["words"], group["words"]) >= TOGETHER:
                group["asked"].append(item["asked"])
                group["words"] |= item["words"]
                group["last"] = max(group["last"], item["at"])
                break
        else:
            groups.append({"asked": [item["asked"]], "words": set(item["words"]), "last": item["at"]})
    groups.sort(key=lambda g: (len(g["asked"]), g["last"]), reverse=True)
    return groups


def tried_path() -> Path:
    from .soul import workspace

    return workspace() / "gaps.json"


def tried() -> list[dict]:
    try:
        data = json.loads(tried_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [e for e in data if isinstance(e, dict)] if isinstance(data, list) else []


def note_attempt(asked: str, outcome: str, now: float | None = None) -> None:
    now = time.time() if now is None else float(now)
    log = tried()
    words = sorted(keywords(asked))
    for entry in log:
        if _overlap(set(entry.get("words") or []), set(words)) >= TOGETHER:
            entry["tries"] = int(entry.get("tries") or 0) + 1
            entry["at"] = now
            entry["outcome"] = str(outcome)[:200]
            break
    else:
        log.append({"words": words, "asked": str(asked)[:300], "tries": 1, "at": now,
                    "outcome": str(outcome)[:200]})
    log = log[-80:]
    try:
        from .soul import ensure

        ensure()
        tmp = tried_path().with_name(tried_path().name + ".tmp")
        tmp.write_text(json.dumps(log, indent=2), encoding="utf-8")
        os.replace(tmp, tried_path())
    except OSError:
        pass


def _spent(group: dict, log: list[dict], now: float) -> bool:
    """True when this gap has had its chances, or had one too recently."""
    for entry in log:
        if _overlap(set(entry.get("words") or []), group["words"]) < TOGETHER:
            continue
        if int(entry.get("tries") or 0) >= ATTEMPTS:
            return True
        if now - float(entry.get("at") or 0) < COOL_OFF:
            return True
    return False


def several(interactions: list[dict], limit: int = 5, now: float | None = None,
            include_spent: bool = False, handled=None) -> list[dict]:
    """Every gap worth a go, biggest first - for looking at all of them at once.

    Ada-SI's Scout proposes two to ten tools in one batch and has you approve each. This is the same idea
    with the invention taken out: the list is not what a model imagines might be useful, it is what he
    actually asked for and did not get. Building them is a separate, attended step (`jarvis gaps build`),
    because several new skills arriving unwatched is a bigger thing than one.
    """
    now = time.time() if now is None else float(now)
    log = tried()
    out = []
    for group in cluster(misses(interactions, now, handled)):
        spent = _spent(group, log, now)
        if spent and not include_spent:
            continue
        out.append({"asked": group["asked"][-1], "times": len(group["asked"]),
                    "words": sorted(group["words"]), "phrasings": list(group["asked"]),
                    "last": group["last"], "spent": spent})
        if len(out) >= max(1, int(limit)):
            break
    return out


def worth_trying(interactions: list[dict], now: float | None = None, handled=None) -> dict | None:
    """The gap to attempt next, or None when there is nothing fair to try.

    Returns {"asked": the phrasing to build from, "times": how often he has asked, "words": [...]}.
    """
    now = time.time() if now is None else float(now)
    log = tried()
    for group in cluster(misses(interactions, now, handled)):
        if _spent(group, log, now):
            continue
        return {"asked": group["asked"][-1], "times": len(group["asked"]),
                "words": sorted(group["words"]), "phrasings": list(group["asked"])}
    return None
