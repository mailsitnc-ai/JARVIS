"""Autonomy earned one kind of change at a time, instead of one switch for all of them.

`jarvis autonomy on` is a single answer to a question that has several: letting JARVIS repair a skill
that crashes is not the same risk as letting it rewrite its own source, and a system that has to be
fully trusted or fully supervised will be left on the wrong setting either way.

So each *kind* of change earns its own licence by surviving probation, and loses it the moment one of
its changes has to be rolled back. The count is derived from the ledger rather than stored in a file:
trust that can be edited is not trust, it is a number.

Four modes, and a stop that overrides all of them:

    off      nothing changes itself
    propose  it prepares a change and waits for you
    earned   propose, until a kind has earned its licence - then that kind applies itself  (default)
    auto     every kind in scope applies itself

`earned` had a hole in it that made the whole loop depend on a person: a kind earns its licence by
surviving probation, surviving probation requires having been applied, and being applied required the
licence. Nothing could ever start, so the first five changes of every kind had to be approved by hand -
and "self-evolving, once you approve the first five" is not the thing it says on the tin.

So there is a **provisional licence**. While a kind has no history and nothing against it, it may apply
changes one at a time, each one watched, and a single rollback takes the licence away for FORGIVE days.
One at a time is what makes that safe: there is never more than one unproven change of a kind in flight,
so a bad afternoon costs one skill rather than five.

It is only honest because of the checker (`evolution_engine/checker.py`). What a person was really doing
in those five approvals was judging whether the thing was *right* - and until something else could judge
that, taking them out of the loop would have been removing the only check rather than replacing it.

Two kinds are held back further than the modes alone would hold them, each behind its own switch:

    patch    changing JARVIS's own source. Always a separate yes, in any mode, because the thing being
             changed is the thing doing the changing.
    invent   building a capability you never asked for in words, inferred from how you use it. The
             discipline that kept /skills free of junk was "only what was asked for and refused", and
             lifting it should be a decision somebody made rather than something that drifted in.

Both still have to earn their licence on top of that, like every other kind.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from . import clock

MODES = ("off", "propose", "earned", "auto")
EARN = 5             # changes of a kind that must survive probation before it is trusted
FORGIVE = 30.0       # days after a rollback before that kind can start earning again
KINDS = ("skill", "repair", "retire", "guideline", "invent", "patch")

# Kinds that may bootstrap their own licence, one change at a time. Deliberately the cheap, undoable
# ones: a skill that was built from nothing can be deleted and a repair can be put back. The two behind
# their own switches are not here, and neither is `retire`, because retiring is a guess about what he
# stopped wanting and a wrong guess there is not visible until he looks for the thing.
BOOTSTRAP_KINDS = ("skill", "repair")


def _state_path() -> Path:
    from .ledger import home

    return home() / "trust.json"


def stop_path() -> Path:
    from .ledger import home

    return home() / "STOP"


def _state() -> dict:
    try:
        data = json.loads(_state_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write(data: dict) -> None:
    try:
        _state_path().parent.mkdir(parents=True, exist_ok=True)
        tmp = _state_path().with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=1, default=str), encoding="utf-8")
        tmp.replace(_state_path())
    except OSError:
        pass


def mode() -> str:
    found = str(_state().get("mode") or "earned").lower()
    return found if found in MODES else "earned"


def set_mode(wanted: str) -> str:
    clean = str(wanted or "").strip().lower()
    if clean not in MODES:
        raise ValueError(f"mode is one of {', '.join(MODES)}")
    _write({**_state(), "mode": clean})
    from . import ledger

    ledger.log("mode_set", mode=clean)
    return clean


def patches_allowed() -> bool:
    return bool(_state().get("patches"))


def allow_patches(on: bool) -> bool:
    _write({**_state(), "patches": bool(on)})
    from . import ledger

    ledger.log("patches_allowed", on=bool(on))
    return bool(on)


def bootstrapping() -> bool:
    """May a kind with no history apply one change at a time to earn its first survivals?"""
    return bool(_state().get("bootstrap", True))


def allow_bootstrap(on: bool) -> bool:
    _write({**_state(), "bootstrap": bool(on)})
    from . import ledger

    ledger.log("bootstrap_allowed", on=bool(on))
    return bool(on)


def in_flight(kind: str) -> int:
    """Unsettled changes of this kind. Provisional authority is for one at a time, and this is the one."""
    from . import probation

    return sum(1 for row in probation.watching() if row.get("kind") == kind)


def provisional(kind: str, now: float | None = None) -> tuple[bool, str]:
    """May this kind apply a change on a provisional licence? (verdict, why)

    Three conditions, all of them necessary. The kind must be one of the cheap undoable ones; it must
    have nothing against it, because a rollback is exactly the evidence this licence is not warranted;
    and there must be nothing of its kind already being watched, which is what keeps a bad run to one
    change instead of a morning's worth.
    """
    now = clock.now() if now is None else float(now)
    if not bootstrapping():
        return False, "bootstrapping is off"
    if kind not in BOOTSTRAP_KINDS:
        return False, f"'{kind}' is not a kind that may bootstrap itself"
    row = record(kind)
    if row["last_rollback"] and now - row["last_rollback"] < FORGIVE * 86400:
        return False, f"'{kind}' had a change rolled back; it waits {FORGIVE:.0f} days"
    if row["survived"] >= EARN:
        return False, f"'{kind}' has earned its licence outright"
    waiting = in_flight(kind)
    if waiting:
        return False, (f"one '{kind}' change is already being watched - provisional means one at a time, "
                       f"so this waits for that verdict")
    return True, (f"provisional: '{kind}' has {row['survived']} of {EARN} survivals and nothing against "
                  f"it, so it may try one more, watched")


def inventing_allowed() -> bool:
    return bool(_state().get("inventing"))


def allow_inventing(on: bool) -> bool:
    """Let it build things you never asked for, inferred from how you use it.

    Off, the ideas are still noticed and still listed - they just wait for you. That is deliberate: the
    noticing is useful on its own, and silence would make the switch look like it turns the thinking off
    rather than the building.
    """
    _write({**_state(), "inventing": bool(on)})
    from . import ledger

    ledger.log("inventing_allowed", on=bool(on))
    return bool(on)


# ---- the emergency stop -------------------------------------------------------------------------

def stopped() -> bool:
    """A file, not a setting, so it can be made by hand when nothing else is answering."""
    return stop_path().is_file()


def stop(why: str = "") -> bool:
    try:
        stop_path().parent.mkdir(parents=True, exist_ok=True)
        stop_path().write_text(f"{time.strftime('%Y-%m-%d %H:%M')} {why}\n", encoding="utf-8")
    except OSError:
        return False
    from . import ledger

    ledger.log("stopped", why=why)
    return True


def resume() -> bool:
    try:
        stop_path().unlink()
    except OSError:
        return False
    from . import ledger

    ledger.log("resumed")
    return True


# ---- what has been earned -----------------------------------------------------------------------

def record(kind: str, limit: int = 400) -> dict:
    """This kind's history, read back out of the ledger: survived, rolled back, and when."""
    from . import ledger

    survived = rolled_back = 0
    last_rollback = 0.0
    for entry in ledger.read(limit=limit):
        event = str(entry.get("event") or "")
        if not event.startswith("probation_") or entry.get("kind") != kind:
            continue
        if event in ("probation_keep", "probation_ineffective"):
            if last_rollback:
                continue                      # only what has survived SINCE the last rollback counts
            survived += 1
        elif event in ("probation_reverted", "probation_revert_failed"):
            rolled_back += 1
            last_rollback = max(last_rollback, float(entry.get("at") or 0))
    return {"kind": kind, "survived": survived, "rolled_back": rolled_back,
            "last_rollback": last_rollback}


def earned(kind: str, now: float | None = None) -> bool:
    """Has this kind earned the right to apply itself?"""
    now = clock.now() if now is None else float(now)
    row = record(kind)
    if row["last_rollback"] and now - row["last_rollback"] < FORGIVE * 86400:
        return False                          # a rollback costs the licence for a while
    return row["survived"] >= EARN


def may_apply(kind: str, now: float | None = None) -> tuple[bool, str]:
    """May a change of this kind apply itself without being asked? (verdict, why - in plain words)"""
    if stopped():
        return False, "everything is stopped (jarvis evolution resume)"
    how = mode()
    if how == "off":
        return False, "evolution is off"
    if kind == "patch" and not patches_allowed():
        return False, "changing my own source always needs a separate yes (jarvis evolution patches on)"
    if kind == "invent" and not inventing_allowed():
        return False, ("building things you didn't ask for needs a separate yes "
                       "(jarvis evolution inventing on)")
    if how == "propose":
        return False, "in propose mode I prepare changes and wait for you"
    if how == "auto":
        return True, "auto mode"
    row = record(kind)
    if earned(kind, now):
        return True, f"'{kind}' has earned it - {row['survived']} change(s) survived probation"
    if row["last_rollback"]:
        return False, (f"'{kind}' lost its licence when a change was rolled back; "
                       f"it earns it back after {FORGIVE:.0f} days without one")
    allowed, why = provisional(kind, now)
    if allowed:
        return True, why
    return False, f"'{kind}' has {row['survived']} of {EARN} survived changes so far - {why}"


def summary(now: float | None = None) -> list[dict]:
    rows = []
    for kind in KINDS:
        row = record(kind)
        ok, why = may_apply(kind, now)
        rows.append({**row, "trusted": ok, "why": why, "in_flight": in_flight(kind),
                     "on_licence": earned(kind, now),
                     "provisional": ok and not earned(kind, now) and mode() == "earned"})
    return rows
