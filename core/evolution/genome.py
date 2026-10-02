"""Improving the thing that does the improving: short rules added to the forge's own prompt.

JARVIS already feeds past mistakes back into drafting - that is the learning store, and it is credulous.
A lesson gets added because something went wrong once, and nothing ever checks whether telling the model
about it helped, hurt, or quietly crowded out the instruction that mattered. Prompts rot that way: every
rule looks sensible on the day it is written and the pile as a whole gets worse.

So a candidate rule here has to earn its place against the benchmark, and the bar is deliberately mean:

  paired runs      the same tasks forged with the rule and without it, several times over, because one
                   run of a language model tells you almost nothing
  every round      it must be at least as good in EVERY pair, not better on average - an average hides
                   a rule that helps twice and ruins the third
  both halves      the fixed tasks AND the ones learned from real use. A rule that games three puzzles
                   while making your actual requests worse is the exact failure this is here to stop
  then probation   adopted rules are still watched, and dropped if the benchmark falls afterwards

Most candidates will not survive that, which is the point. A prompt that only grows is a prompt nobody
can reason about.
"""
from __future__ import annotations

import json
import uuid
from pathlib import Path

from . import clock, ledger

MAX_ADOPTED = 6      # the whole point is a short list; a prompt that only grows is unreadable
ROUNDS = 2           # paired benchmark runs per trial
MAX_LEN = 180        # a guideline is a sentence, not an essay

_trialling: str = ""     # the candidate currently being measured, if any


def path() -> Path:
    return ledger.home() / "genome.json"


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


def guidelines() -> list[str]:
    """What the forge is currently told, on top of its fixed contract. Read on every draft."""
    out = [r["text"] for r in _load() if r.get("state") == "adopted"][:MAX_ADOPTED]
    if _trialling:
        out = out + [_trialling]
    return out


def suggest(text: str, source: str = "lesson") -> dict | None:
    """Put a rule forward. It does nothing until it has been measured."""
    clean = " ".join(str(text or "").split())[:MAX_LEN]
    if len(clean) < 15:
        return None
    rows = _load()
    if any(r["text"].lower() == clean.lower() for r in rows):
        return None
    entry = {"id": uuid.uuid4().hex[:8], "text": clean, "source": str(source),
             "state": "candidate", "added": clock.now()}
    rows.append(entry)
    _save(rows[-40:])
    ledger.log("guideline_suggested", ref=entry["id"], text=clean[:120], source=source)
    return entry


def candidates() -> list[dict]:
    return [r for r in _load() if r.get("state") == "candidate"]


def adopted() -> list[dict]:
    return [r for r in _load() if r.get("state") == "adopted"]


def _set_state(gid: str, state: str, why: str = "") -> dict | None:
    rows = _load()
    for row in rows:
        if row.get("id") == gid:
            row["state"] = state
            row["why"] = str(why)[:240]
            row["settled"] = clock.now()
            _save(rows)
            ledger.log("guideline_" + state, ref=gid, text=row["text"][:120], why=why[:160])
            return row
    return None


def adopt(gid: str, why: str = "") -> dict | None:
    return _set_state(gid, "adopted", why)


def drop(gid: str, why: str = "") -> dict | None:
    return _set_state(gid, "dropped", why)


def better(with_rule: dict, without: dict) -> bool:
    """Was this round at least as good with the rule, on both halves?"""
    if with_rule["score"] < without["score"]:
        return False
    mine, theirs = with_rule.get("learned_score"), without.get("learned_score")
    if mine is not None and theirs is not None and mine < theirs:
        return False
    return True


def strictly_better(pairs: list[tuple[dict, dict]]) -> bool:
    """At least one round has to actually gain. Never-worse is not a reason to add a rule."""
    return any(w["score"] > o["score"] or
               ((w.get("learned_score") or 0) > (o.get("learned_score") or 0)) for w, o in pairs)


def trial(candidate: dict, run_benchmark, rounds: int = ROUNDS) -> tuple[bool, str, list]:
    """Measure one candidate. `run_benchmark()` is called with the rule on and off, in pairs.

    Returns (adopt it, why, the pairs) - and always leaves the trial flag cleared, however it ends,
    because a crash mid-trial that left a rule silently active would poison every later draft.
    """
    global _trialling
    pairs = []
    try:
        for _ in range(max(1, int(rounds))):
            _trialling = candidate["text"]
            with_rule = run_benchmark()
            _trialling = ""
            without = run_benchmark()
            pairs.append((with_rule, without))
            if not better(with_rule, without):
                return False, (f"it was worse in one of the paired runs "
                               f"({with_rule['score']:.2f} with, {without['score']:.2f} without)"), pairs
    except Exception as exc:
        return False, f"the trial went wrong: {type(exc).__name__}: {exc}", pairs
    finally:
        _trialling = ""
    if not strictly_better(pairs):
        return False, "it never actually made anything better - not worse is not a reason", pairs
    gained = sum(w["score"] - o["score"] for w, o in pairs) / len(pairs)
    return True, f"better or equal in all {len(pairs)} paired run(s), average gain {gained:+.3f}", pairs


def consider(candidate: dict, run_benchmark, rounds: int = ROUNDS) -> tuple[bool, str]:
    """Trial it and act on the answer."""
    keep, why, _pairs = trial(candidate, run_benchmark, rounds)
    (adopt if keep else drop)(candidate["id"], why)
    return keep, why


def from_lessons(lessons, limit: int = 3) -> list[dict]:
    """Turn what keeps going wrong in drafting into candidate rules.

    Only repetition counts. A mistake made once is an accident; the same mistake in four drafts is
    something the prompt is failing to say.
    """
    counts: dict[str, int] = {}
    for line in lessons or []:
        text = " ".join(str(line).split())
        if len(text) < 15:
            continue
        counts[text] = counts.get(text, 0) + 1
    repeated = sorted((t for t, n in counts.items() if n >= 2), key=lambda t: -counts[t])
    made = []
    for text in repeated[:max(1, int(limit))]:
        entry = suggest(text, source="lesson")
        if entry:
            made.append(entry)
    return made


def reset_trial() -> None:
    """Clear the trial flag. Called on start-up, in case a crash left one set."""
    global _trialling
    _trialling = ""
