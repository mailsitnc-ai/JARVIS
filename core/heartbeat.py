"""The heartbeat: every half hour, turn what happened into what is known.

JARVIS has kept a journal for a while - one line per request, thirty days of them (core/journal.py). That
is a record, not a memory. Nothing ever read it back and decided that "the repository is public, so no
secrets in files" is a thing worth knowing next month, while "open chrome" is not. A log you never distil
is just disk that grows.

So a second, quieter turn runs in the background. It is handed the journal since it last looked and the
current MEMORY.md, and it hands back a new MEMORY.md. The user never sees this turn happen; they see that
tomorrow JARVIS already knows something it was told today.

The scope is enforced here rather than requested in the prompt. This pass can write exactly one file -
`soul.write("memory", ...)` is the only call it makes - so however the model is steered, cajoled or
prompt-injected by something that ended up in the journal, it cannot reach SOUL.md, HABITS.md or anything
else. And a rewrite that would throw away most of what is already known is refused: a model having a bad
minute should not be able to give JARVIS amnesia.

This is Ada-SI's HEARTBEAT.md pass (github.com/nazirlouis/Ada-SI), which consolidates daily logs into
MEMORY under the same one-file rule.
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

from . import journal, soul

GAP = 30 * 60.0      # how often it looks, when nothing says otherwise
SETTLE = 90.0        # and never sooner than this after a launch: let JARVIS finish waking up
TAIL = 60            # at most this many journal lines in one pass
FLOOR = 3            # fewer new lines than this isn't worth a model call
SHRINK = 0.45        # a rewrite keeping less than this much of what was known is refused

RULES = (
    "You are JARVIS's memory, doing its half-hourly pass. Nobody sees this turn.\n"
    "You are given WHAT IS KNOWN (the current MEMORY.md) and WHAT HAPPENED (journal lines since the last "
    "pass). Return the complete new MEMORY.md and nothing else - no preamble, no explanation, no code "
    "fence.\n"
    "Keep: names, relationships, deadlines, decisions he asked you to remember, standing preferences, "
    "constraints, long-running projects, how his machine and his setup are arranged.\n"
    "Drop: anything that was only true for an afternoon. Moods, grumbles, one-off requests, 'open chrome', "
    "what a command returned. Weather, not climate.\n"
    "Never invent. If the lines do not support a fact, it does not go in. If nothing new is worth keeping, "
    "return WHAT IS KNOWN back, unchanged and complete.\n"
    "Never write down a password, key, token or card number, even if one appears in the lines.\n"
    "Merge into the fact that is already there rather than adding a second version of it. Keep it short - "
    "markdown bullets under a few headings, and never more than about 2000 characters."
)


def state_path() -> Path:
    return soul.workspace() / "heartbeat.json"


def state() -> dict:
    try:
        data = json.loads(state_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def remember_state(**fields) -> None:
    data = state()
    data.update(fields)
    try:
        soul.ensure()
        tmp = state_path().with_name(state_path().name + ".tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        os.replace(tmp, state_path())
    except OSError:
        pass


def fresh(entries: list[dict], since: float) -> list[dict]:
    """The journal lines written after the last pass looked."""
    return [e for e in entries if float(e.get("at") or 0) > since][-TAIL:]


def material(entries: list[dict]) -> str:
    """The new journal lines, as the model sees them: what was asked, and how it went."""
    lines = []
    for entry in entries:
        asked = str(entry.get("asked") or "").strip()
        if not asked:
            continue
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(float(entry.get("at") or 0)))
        answer = " ".join(str(entry.get("answer") or "").split())[:160]
        lines.append(f"[{when}] {asked}" + (f"\n    -> {answer}" if answer else ""))
    return "\n".join(lines)


def tidy(text: str) -> str:
    """What came back, with the fence and the throat-clearing taken off."""
    body = str(text or "").strip()
    if body.startswith("```"):
        body = body.split("\n", 1)[-1] if "\n" in body else ""
        if body.rstrip().endswith("```"):
            body = body.rstrip()[:-3]
    return body.strip()


def sane(was: str, now: str) -> tuple[bool, str]:
    """Is this new MEMORY.md a memory, or an accident?"""
    if not now:
        return False, "came back empty"
    if len(now) > soul.CAP:
        return False, "came back longer than a soul file may be"
    kept = len(now.strip())
    had = len(was.strip())
    if had > 400 and kept < had * SHRINK:
        return False, f"would have thrown away most of what was known ({had} -> {kept} characters)"
    if "```" in now:
        return False, "came back as code rather than notes"
    return True, ""


def consolidate(llm, known: str, happened: str) -> str:
    """One model call: what is known plus what happened, in, the new MEMORY.md out. "" if nothing doing."""
    body = (f"=== WHAT IS KNOWN (current MEMORY.md) ===\n{known.strip() or '(nothing yet)'}\n\n"
            f"=== WHAT HAPPENED (journal since the last pass) ===\n{happened}\n\n"
            "Return the complete new MEMORY.md.")
    text = llm.complete(messages=[{"role": "system", "content": RULES}, {"role": "user", "content": body}],
                        temperature=0.0, max_tokens=700, role="memory")
    return tidy(text)


def tick(llm, *, entries: list[dict] | None = None, now: float | None = None, force: bool = False) -> str:
    """One pass. Returns a line worth showing, or "" when there was nothing to do.

    Everything it needs is injected, so the decision to write and the decision not to are both testable
    without a clock, a model or a disk.
    """
    now = time.time() if now is None else float(now)
    saved = state()
    entries = journal.read(now) if entries is None else entries
    new = fresh(entries, float(saved.get("seen") or 0))
    if len(new) < FLOOR and not force:
        return ""
    happened = material(new)
    if not happened:
        remember_state(seen=now, ran=now)
        return ""
    known = soul.read("memory")
    try:
        proposed = consolidate(llm, known, happened)
    except Exception as exc:
        remember_state(ran=now, trouble=str(exc)[:200])
        return ""
    ok, why = sane(known, proposed)
    high = max([float(e.get("at") or 0) for e in new] + [float(saved.get("seen") or 0)])
    if not ok:
        remember_state(seen=high, ran=now, trouble=why)
        return ""
    result = soul.write("memory", proposed, why=f"heartbeat: {len(new)} new journal lines")
    remember_state(seen=high, ran=now, runs=int(saved.get("runs") or 0) + 1, trouble="")
    if not result.get("changed"):
        return ""
    return f"Memory kept up: {len(new)} thing(s) considered, MEMORY.md rewritten."


def due(settings, now: float | None = None) -> bool:
    now = time.time() if now is None else float(now)
    gap = max(60.0, float(settings.get("soul.heartbeat_minutes", 30)) * 60.0)
    return now - float(state().get("ran") or 0) >= gap


def start(settings, llm_for, emit=None) -> threading.Thread | None:
    """Run the pass in the background for as long as JARVIS is up.

    `llm_for` is a callable returning the router, not the router itself: the engine rebuilds it when the
    model is switched, and a heartbeat holding the old one would keep calling a provider nobody chose.
    """
    if not settings.get("soul.heartbeat", True):
        return None

    def loop():
        time.sleep(SETTLE)
        while True:
            try:
                if due(settings):
                    llm = llm_for()
                    if llm is not None:
                        said = tick(llm)
                        if said and emit:
                            emit(said)
            except Exception:
                pass
            time.sleep(60.0)

    thread = threading.Thread(target=loop, name="jarvis-heartbeat", daemon=True)
    thread.start()
    return thread
