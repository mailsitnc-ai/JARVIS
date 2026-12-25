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
from . import (bench, cases, charter, genome, goals, ideas, ledger, probation, proposals, service,
               telemetry, triggers, trust)

BUDGET = 2                # changes applied per pass
DRIFT_DAYS = 7.0          # how often the benchmark is re-run to check for drift
GOALS_HOURS = 24.0        # how often it steps back and looks at what KEEPS going wrong
SERVICE_HOURS = 24.0      # how often it asks whether it has actually been any use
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

    # 2. Notice. Crashes from telemetry, requests nothing could handle, and - the one that is about
    #    being useful rather than about being correct - a fortnight of serving you badly.
    triggers.from_crashes()
    try:
        triggers.from_gaps(hands.gaps())
    except Exception:
        pass
    try:
        triggers.from_service(now)
    except Exception:
        pass
    try:
        triggers.from_silence(now)      # what stopped happening, which nothing else looks for
    except Exception:
        pass

    # 3. Act, within the budget and only where trust allows - and, of the things it could do, the ones
    #    that serve what it is trying to become first. A crash is still a crash and still gets dealt with;
    #    the charter decides between two things that are both worth doing.
    spent = 0
    for item in charter.in_order(proposals.pending()):
        if spent >= max(0, int(budget)):
            break
        if item.get("needs_person"):
            continue              # inferred from wording: always a person's call
        allowed, why = trust.may_apply(item["kind"], now)
        if not allowed:
            continue
        done, detail = _carry_out(hands, item)
        proposals.mark(item["id"], "applied" if done else "failed", detail)
        if done:
            charter.served(item, now)
        said.append(detail)
        spent += 1

    # 4. Once a day, step back: what keeps going wrong, rather than what went wrong this morning.
    if _goals_due(now):
        goals.refresh(now)
        said += goals.pursue(hands, budget=1, now=now)
        ledger.log("goals_pass", open=len(goals.open_goals()))

    # 4c. Once a week, the question none of the others ask: what kind of assistant is it failing to be?
    #     This is the only place the loop sets its own direction rather than answering something that
    #     happened, so it is the slowest thing here and the one that only ever proposes.
    if charter.due(now):
        outcome = charter.review(now)
        for aim in outcome["taken"]:
            said.append(f"I have decided I should {aim[0].lower() + aim[1:]}.")
        for aim in outcome["dropped"]:
            said.append(f"I have stopped trying to {aim[0].lower() + aim[1:]} - nothing came of it.")
        try:
            for item in charter.pursue(now):
                said.append(f"Nothing I am doing serves \u201c{item['target']}\u201d - it is in the list "
                            f"for you.")
        except Exception:
            pass

    # 4b. Once a day, two questions about the whole thing rather than its parts: how well did it serve
    #     you, and what does the way you use it imply that nobody has asked for.
    if _service_due(now):
        said += _take_a_reading(now)
        try:
            for idea in ideas.refresh(now):
                said.append(f"I noticed something: {idea['why']}.")
        except Exception:
            pass

    # 5. Tidy up after itself.
    proposals.stale()
    ledger.prune(now)
    service.prune(now)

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


def _service_due(now: float) -> bool:
    last = ledger.read(event="service_pass", limit=1)
    return not last or (now - float(last[0].get("at") or 0)) >= SERVICE_HOURS * 3600


def _take_a_reading(now: float) -> list[str]:
    """Record how well it has served you, and say so when there is enough to say it with.

    The reading is taken every day and folded into the baseline only when it is believable, so a quiet
    fortnight leaves the baseline alone rather than setting a low bar out of eleven turns.
    """
    reading = service.reading(now=now)
    ledger.log("service_pass", turns=reading["turns"], enough=reading["enough"],
               score=reading["score"], suspect=reading.get("suspect"))
    if not reading["enough"]:
        return []
    if reading.get("suspect"):
        # Say it out loud rather than banking it. This is the one reading that must not become the bar.
        return [f"My score held at {reading['score']:.2f}, but {reading['suspect_why']}. "
                f"I am not treating that as a good fortnight."]
    baseline = service.load_baseline()
    service.save_reading(reading, now)
    if baseline is None:
        return [f"First reading of how well I actually serve you: {reading['score']:.2f} "
                f"over {reading['turns']} turns."]
    moved = reading["score"] - baseline["score"]
    if abs(moved) < service.NOISE:
        return []
    return [f"How well I serve you has {'risen' if moved > 0 else 'fallen'} from "
            f"{baseline['score']:.2f} to {reading['score']:.2f} over {reading['turns']} turns."]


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
        if kind == "invent":
            # Something you never asked for, read off how you work. It is built like any other skill and
            # watched like any other skill - the difference is only where the idea came from.
            ok, name, detail = hands.build(item.get("request") or target)
            if ok:
                probation.start("invent", name, why=item["why"])
                return True, (f"Built '{name}' off my own back - {item['why']}. Watching it, and it is "
                              f"yours to retire if I read you wrong.")
            return False, f"Tried to build an idea about '{target}' and couldn't: {detail}"
        if kind == "patch":
            return _patch(hands, item)
        if kind == "retire":
            ok = hands.retire(target)
            return (True, f"Retired '{target}' - unused for months.") if ok else (False, f"Couldn't retire '{target}'.")
        if kind == "quiet":
            # He is the only one who knows whether a quiet skill is finished with or bad, which is why
            # this is never applied on its own. Approving it means "yes, I am done with that".
            ok = hands.retire(target)
            return ((True, f"Retired '{target}' - you had stopped using it.") if ok
                    else (False, f"Couldn't retire '{target}'."))
        if kind == "aim":
            # An aim it set itself, which he has now agreed with. That makes it an ordinary build.
            ok, name, detail = hands.build(item.get("request") or target)
            if ok:
                probation.start("skill", name, why=item["why"])
                return True, f"Built '{name}' toward something I decided I should be better at. Watching it."
            return False, f"Tried to build toward '{target}' and couldn't: {detail}"
        if kind == "investigate":
            # Never reached by the loop - these are always raised needs_person - but a person can approve
            # one from the list, and "I don't know how to carry out an investigate proposal" is a daft
            # thing to say about a note that was addressed to them in the first place.
            return True, (f"Noted about '{target}': {item['why']}. There is nothing for me to change "
                          f"here - it is written down so it stops being raised at you every pass.")
    except Exception as exc:
        return False, f"{kind} of '{target}' went wrong: {type(exc).__name__}: {exc}"
    return False, f"I don't know how to carry out a '{kind}' proposal."


def _patch(hands, item: dict) -> tuple[bool, str]:
    """Change one of JARVIS's own source files, and put the change on probation.

    Two things are true of a patch that are not true of anything else here. The source it replaced is read
    before the edit and kept, because afterwards it is gone. And the thing it is judged on is the whole
    assistant rather than one skill, measured from the restart that makes the new code live - which is
    also why nothing is judged the same afternoon it was changed.
    """
    before = service.system_health(since=max(0.0, clock.now() - service.WINDOW * 86400))
    ok, rel, detail = hands.patch(item["target"], item["why"])
    if not ok:
        return False, f"Tried to change my own {rel or 'source'} and didn't: {detail}"
    previous = ""
    kept = getattr(hands, "_before_patch", None)
    if isinstance(kept, tuple) and len(kept) == 2 and kept[0] == rel:
        previous = kept[1]
    probation.start("patch", rel, before=before, previous_code=previous, runs_at_start=0,
                    why=item["why"])
    if not previous:
        # It landed, and the version it replaced did not reach probation. Say so rather than promising a
        # rollback that would find nothing to restore.
        ledger.log("patch_unrecoverable", file=rel, why=item["why"][:160])
        return True, (f"Changed my own {rel} - {item['why']}. I could not keep the version it replaced, "
                      f"so undoing this is a git revert rather than something I can do myself.")
    return True, (f"Changed my own {rel} - {item['why']}. It takes effect when I next start, and I am "
                  f"watching how well I serve you afterwards; it goes back if that gets worse.")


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
    these few methods, so what it cannot do is readable in one screen.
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

    def patch(self, subject: str, why: str) -> tuple[bool, str, str]:
        """Rewrite one of JARVIS's own source files. (worked, which file, what happened)"""
        return False, "", "this machine cannot change its own source"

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
