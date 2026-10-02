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

Patches to JARVIS's own source always need a separate yes, in any mode, because the thing being changed
is the thing doing the changing.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from . import clock

MODES = ("off", "propose", "earned", "auto")
EARN = 5             # changes of a kind that must survive probation before it is trusted
FORGIVE = 30.0       # days after a rollback before that kind can start earning again
KINDS = ("skill", "repair", "retire", "guideline", "patch")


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
    return False, f"'{kind}' has {row['survived']} of {EARN} survived changes so far"


def summary(now: float | None = None) -> list[dict]:
    rows = []
    for kind in KINDS:
        row = record(kind)
        ok, why = may_apply(kind, now)
        rows.append({**row, "trusted": ok, "why": why})
    return rows
