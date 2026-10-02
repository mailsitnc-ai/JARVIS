"""The pass that actually does something about what the loop noticed.

Everything else here watches, measures and writes things down. This is where JARVIS acts on it - and
where the restraint has to live, because a system that can repair itself can also repair itself into a
hole in an afternoon.

Three limits do that work. A **budget**: at most a couple of changes per pass, so a bad day cannot
rewrite everything. **Earned trust**: a kind of change applies itself only if its record says it may,
and otherwise waits in the proposal list. And **probation**: whatever it does change is watched
afterwards and taken back if it made things worse.

The order matters. Probation is swept first, so a change that already failed is undone before anything
new is built on top of it.
"""
from __future__ import annotations

import time

from . import clock
from . import bench, cases, genome, goals, ledger, probation, proposals, telemetry, triggers, trust

BUDGET = 2                # changes applied per pass
DRIFT_DAYS = 7.0          # how often the benchmark is re-run to check for drift
GOALS_HOURS = 24.0        # how often it steps back and looks at what KEEPS going wrong
PASS_HOURS = 6.0          # how often this pass runs


def due(now: float | None = None) -> bool:
    now = clock.now() if now is None else float(now)
    last = ledger.read(event="maintenance", limit=1)
    return not last or (now - float(last[0].get("at") or 0)) >= PASS_HOURS * 3600


def drift_due(now: float | None = None) -> bool:
    now = clock.now() if now is None else float(now)
    last = ledger.read(event="drift", limit=1)
    return not last or (now - float(last[0].get("at") or 0)) >= DRIFT_DAYS * 86400


def run(hands, now: float | None = None, budget: int = BUDGET) -> list[str]:
    """One maintenance pass. `hands` is what JARVIS can actually do - see Hands below. Returns what
    happened, in sentences, for the panel and the log."""
    now = clock.now() if now is None else float(now)
    said: list[str] = []

    if trust.stopped():
        return ["Evolution is stopped - nothing was done."]
    if trust.mode() == "off":
        return []

    # 1. Undo anything that has already proved to be a mistake, before building on top of it.
    said += probation.sweep(hands.health, hands.roll_back, now)

    # 2. Notice. Crashes from telemetry, and requests nothing could handle.
    triggers.from_crashes()
    try:
        triggers.from_gaps(hands.gaps())
    except Exception:
        pass

    # 3. Act, within the budget and only where trust allows.
    spent = 0
    for item in proposals.pending():
        if spent >= max(0, int(budget)):
            break
        if item.get("needs_person"):
            continue              # inferred from wording: always a person's call
        allowed, why = trust.may_apply(item["kind"], now)
        if not allowed:
            continue
        done, detail = _carry_out(hands, item)
        proposals.mark(item["id"], "applied" if done else "failed", detail)
        said.append(detail)
        spent += 1

    # 4. Once a day, step back: what keeps going wrong, rather than what went wrong this morning.
    if _goals_due(now):
        goals.refresh(now)
        said += goals.pursue(hands, budget=1, now=now)
        ledger.log("goals_pass", open=len(goals.open_goals()))

    # 5. Tidy up after itself.
    proposals.stale()
    ledger.prune(now)

    # 6. Once a week: check the benchmark has not quietly drifted, and try one new forge rule. Both
    #    cost several benchmark runs, which is minutes, so neither belongs in the six-hourly pass.
    if drift_due(now):
        said += _check_drift(hands, now)
        said += _try_a_rule(hands)

    ledger.log("maintenance", did=len(said), applied=spent)
    return said


def _goals_due(now: float) -> bool:
    last = ledger.read(event="goals_pass", limit=1)
    return not last or (now - float(last[0].get("at") or 0)) >= GOALS_HOURS * 3600


def _try_a_rule(hands) -> list[str]:
    """Harvest a rule from what keeps going wrong in drafting, and measure one candidate.

    Harvesting is free; measuring is four benchmark runs, so exactly one candidate a week gets tried.
    """
    try:
        lessons = hands.lessons()
    except Exception:
        lessons = []
    genome.from_lessons(lessons)
    waiting = genome.candidates()
    if not waiting or not trust.may_apply("guideline")[0]:
        return []
    keep, why = genome.consider(waiting[0], hands.benchmark)
    return [f"New forge rule {'adopted' if keep else 'rejected'}: "
            f"\u201c{waiting[0]['text'][:70]}\u201d - {why}"]


def _carry_out(hands, item: dict) -> tuple[bool, str]:
    """Do one proposal. Whatever changes goes on probation; the health it replaced is remembered."""
    kind, target = item["kind"], item["target"]
    try:
        if kind == "repair":
            before = hands.health(target)
            previous = hands.source(target)
            ok, detail = hands.repair(target, item["why"], cases.cases_for(item.get("request") or target))
            if ok:
                probation.start("repair", target, before=before, previous_code=previous,
                                why=item["why"])
                return True, f"Repaired '{target}' - {item['why']}. Watching it."
            return False, f"Tried to repair '{target}' and couldn't: {detail}"
        if kind == "skill":
            ok, name, detail = hands.build(item.get("request") or target)
            if ok:
                probation.start("skill", name, why=item["why"])
                return True, f"Built '{name}' for something you asked for and didn't get. Watching it."
            return False, f"Tried to build something for '{target}' and couldn't: {detail}"
        if kind == "retire":
            ok = hands.retire(target)
            return (True, f"Retired '{target}' - unused for months.") if ok else (False, f"Couldn't retire '{target}'.")
    except Exception as exc:
        return False, f"{kind} of '{target}' went wrong: {type(exc).__name__}: {exc}"
    return False, f"I don't know how to carry out a '{kind}' proposal."


def _check_drift(hands, now: float) -> list[str]:
    """Re-run the benchmark and say if it has fallen. Expensive, so weekly at most."""
    baseline = bench.load_baseline()
    try:
        result = hands.benchmark()
    except Exception as exc:
        ledger.log("drift", trouble=str(exc)[:200])
        return []
    ok, why = bench.accept(result, baseline)
    ledger.log("drift", score=result["score"], ok=ok, why=why)
    if ok:
        bench.save_baseline(result)
        return []
    proposals.propose("investigate", "benchmark", why,
                      evidence=[f"{r['task']}: {r['passed']}/{r['total']}" for r in result["rows"]],
                      needs_person=True, now=now)
    return [f"The benchmark has drifted: {why}"]


class Hands:
    """What a maintenance pass is allowed to do. JARVIS supplies the real one; tests supply a fake.

    Keeping this an explicit, small surface is the point: everything the loop can do to the machine is
    these six methods, so what it cannot do is readable in one screen.
    """

    def health(self, skill: str) -> dict:
        return telemetry.health(skill)

    def source(self, skill: str) -> str:
        raise NotImplementedError

    def repair(self, skill: str, why: str, known_cases: list) -> tuple[bool, str]:
        raise NotImplementedError

    def build(self, request: str) -> tuple[bool, str, str]:
        raise NotImplementedError

    def retire(self, skill: str) -> bool:
        raise NotImplementedError

    def roll_back(self, entry: dict) -> bool:
        raise NotImplementedError

    def gaps(self) -> list[dict]:
        return []

    def lessons(self) -> list[str]:
        return []

    def request_for(self, subject: str) -> str:
        return subject

    def benchmark(self) -> dict:
        raise NotImplementedError


def start(jarvis, emit=None, settle: float = 180.0, gap: float = 900.0):
    """Run a pass in the background for as long as JARVIS is up.

    Settles for three minutes first, because the first thing a freshly started assistant should do is
    answer, not audit itself. Then it only ever *checks* every fifteen minutes - `due()` keeps the real
    pass to once every six hours, so the cost of having this running is one function call an hour.
    """
    import threading

    def loop():
        time.sleep(settle)
        while True:
            try:
                if due():
                    from .hands import Hands

                    for line in run(Hands(jarvis)):
                        if emit:
                            emit(line)
            except Exception:
                pass
            time.sleep(gap)

    thread = threading.Thread(target=loop, name="jarvis-evolution", daemon=True)
    thread.start()
    return thread
