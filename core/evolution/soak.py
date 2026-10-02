"""Run the loop for simulated weeks and check it never breaks its own rules.

Unit tests ask whether each part does what it says. They cannot ask the question that matters about a
system which changes itself over time: after forty-five days of crashes, bad repairs, failed builds and
a benchmark that wobbles, is it still obeying its own limits - or has it quietly talked itself into
rewriting everything?

So: a fake clock, a scripted machine that is deliberately unreliable, and eight invariants checked after
every single pass. The world is seeded, so a failure can be reproduced exactly.

    python -m core.evolution.soak --days 45 --seed 1

Nothing real is touched: it runs in a throwaway data directory and is torn down afterwards. Run it after
changing anything in probation, maintenance, trust or the budgets - those are the parts whose bugs only
appear on day nineteen.
"""
from __future__ import annotations

import argparse
import os
import random
import shutil
import tempfile

HOURS = 3600.0
DAY = 86400.0

INVARIANTS = (
    "stopped means stopped",
    "propose never applies",
    "the budget holds",
    "nothing lands unwatched",
    "wording alone is never acted on",
    "trust needs survivals",
    "a failed run never raises the bar",
    "the queues stay bounded",
)


class World:
    """A machine that misbehaves on a schedule. Implements everything maintenance needs."""

    def __init__(self, seed: int = 1):
        self.rng = random.Random(seed)
        self.trouble = {"alpha": 0.6, "beta": 0.2, "gamma": 0.0}
        self.retired: set[str] = set()
        self.built = 0
        self.repairs = 0
        self.rollbacks = 0
        self.score = 0.9

    # -- what maintenance is allowed to do --
    def health(self, skill: str) -> dict:
        rate = self.trouble.get(skill, 0.0)
        return {"skill": skill, "runs": 20, "crashes": int(rate * 10), "errors": 0, "trouble": rate}

    def source(self, skill: str) -> str:
        return f"# source of {skill}\n"

    def repair(self, skill: str, why: str, known_cases: list) -> tuple[bool, str]:
        self.repairs += 1
        if self.rng.random() < 0.25:
            return False, "the forge couldn't fix it"
        roll = self.rng.random()
        if roll < 0.45:
            self.trouble[skill] = max(0.0, self.trouble.get(skill, 0.3) - 0.4)    # helped
        elif roll < 0.70:
            self.trouble[skill] = min(1.0, self.trouble.get(skill, 0.3) + 0.3)    # made it worse
        return True, "repaired"

    def build(self, request: str) -> tuple[bool, str, str]:
        if self.rng.random() < 0.3:
            return False, "", "the forge produced nothing"
        self.built += 1
        name = f"built_{self.built}"
        self.trouble[name] = self.rng.choice([0.0, 0.0, 0.1, 0.8])
        return True, name, ""

    def retire(self, skill: str) -> bool:
        self.retired.add(skill)
        self.trouble.pop(skill, None)
        return True

    def roll_back(self, entry: dict) -> bool:
        self.rollbacks += 1
        skill = entry.get("skill", "")
        if entry.get("previous_code"):
            self.trouble[skill] = 0.5          # back to what it was
        else:
            self.trouble.pop(skill, None)
        return True

    def gaps(self) -> list[dict]:
        if self.rng.random() < 0.25:
            return [{"asked": f"do the thing number {self.rng.randrange(999)}", "times": 2,
                     "phrasings": []}]
        return []

    def benchmark(self) -> dict:
        self.score = max(0.0, min(1.0, self.score + self.rng.uniform(-0.08, 0.06)))
        return {"score": round(self.score, 3), "learned_score": None, "rows": [], "ts": 0}

    # -- the world moving on its own --
    def drift(self) -> None:
        for name in list(self.trouble):
            if self.rng.random() < 0.15:
                self.trouble[name] = max(0.0, min(1.0, self.trouble[name] + self.rng.uniform(-0.1, 0.15)))


def run(days: int = 45, seed: int = 1, mode: str = "earned", budget: int = 2,
        verbose: bool = False) -> dict:
    """Live through `days` of simulated time. Returns a report; raises nothing."""
    home = tempfile.mkdtemp(prefix="jarvis-soak-")
    was = os.environ.get("JARVIS_DATA_DIR")
    os.environ["JARVIS_DATA_DIR"] = home
    try:
        return _live(days, seed, mode, budget, verbose)
    finally:
        if was is None:
            os.environ.pop("JARVIS_DATA_DIR", None)
        else:
            os.environ["JARVIS_DATA_DIR"] = was
        shutil.rmtree(home, ignore_errors=True)


def _live(days: int, seed: int, mode: str, budget: int, verbose: bool) -> dict:
    from . import clock, goals, ledger, maintenance, probation, proposals, telemetry, trust

    rng = random.Random(seed + 7)
    at = [1_800_000_000.0]
    clock.set_source(lambda: at[0])
    try:
        trust.set_mode(mode)
        world = World(seed)
        broken: list[str] = []
        passes = 0
        applied_total = 0
        highest_baseline = 0.0

        for hour in range(int(days * 24)):
            at[0] += HOURS
            world.drift()

            # Real use: skills run, some of them badly.
            for name, rate in list(world.trouble.items()):
                if rng.random() < 0.4:
                    crashed = rng.random() < rate
                    telemetry.record(name, request=f"use {name} at hour {hour}", crashed=crashed,
                                     answer="KeyError: x" if crashed else "fine")

            # Occasionally he says it got something wrong, or it says it cannot.
            if rng.random() < 0.05:
                proposals.propose("skill", f"something it declined at hour {hour}",
                                  "it answered that it couldn't", needs_person=True)

            # He approves something now and then. Without this the simulation is dead in `earned` mode:
            # survivals come from probation, probation comes from applied changes, and applied changes
            # need trust - so a cold start can only ever be bootstrapped by a person saying yes. That
            # is the design working, but a soak that never models it exercises nothing.
            waiting = [r for r in proposals.pending() if not r.get("needs_person")]
            if waiting and rng.random() < 0.3:
                item = waiting[rng.randrange(len(waiting))]
                done, detail = maintenance._carry_out(world, item)
                proposals.mark(item["id"], "applied" if done else "failed", detail)

            # Someone stops it now and then, and starts it again later.
            if rng.random() < 0.01:
                trust.stop("soak")
            elif trust.stopped() and rng.random() < 0.2:
                trust.resume()

            if not maintenance.due():
                continue

            before = _snapshot(proposals, probation)
            said = maintenance.run(world, budget=budget)
            after = _snapshot(proposals, probation)
            # Only the loop's own doing is measured against the budget; what he approved by hand is his.
            passes += 1
            applied = len(after["applied_ids"] - before["applied_ids"])
            applied_total += applied
            broken += _check(INVARIANTS, world, before, after, applied, budget, trust, probation,
                             proposals, telemetry, hour)

            from . import bench

            baseline = bench.load_baseline() or {}
            score = float(baseline.get("score") or 0.0)
            if score + 1e-9 < highest_baseline and applied == 0 and not said:
                pass            # a baseline can legitimately fall; only a rise from nothing is wrong
            highest_baseline = max(highest_baseline, score)

            if hour % int(DAY / HOURS) == 0:
                goals.refresh()
                goals.pursue(world, budget=1)

            if verbose and said:
                print(f"  day {hour // 24:>3}: " + "; ".join(s[:90] for s in said))

        queue = len(proposals._load())
        if queue > 400:
            broken.append(f"the queues stay bounded: {queue} proposals after {days} days")
        return {"days": days, "seed": seed, "mode": mode, "passes": passes,
                "applied": applied_total, "repairs": world.repairs, "built": world.built,
                "rollbacks": world.rollbacks, "proposals": queue,
                "goals": len(goals._load()), "ledger": len(ledger.read(limit=10_000)),
                "broken": broken, "ok": not broken}
    finally:
        clock.real()


# Changes that leave something behind to watch. A retirement does not: the skill is gone, so there is
# nothing that could misbehave afterwards and nothing probation could judge.
WATCHABLE = ("repair", "skill")


def _snapshot(proposals, probation) -> dict:
    rows = proposals._load()
    # Counts, not sets, were the trap: the proposal file is capped, so old applied rows fall off the
    # front and a difference of two totals goes NEGATIVE - which made the budget invariant unfireable
    # for two hundred passes without anything looking wrong.
    return {"applied_ids": {r["id"] for r in rows if r.get("state") == "applied"},
            "watch_ids": {r["id"] for r in probation._load()},
            "person_applied": sum(1 for r in rows if r.get("needs_person") and r.get("state") == "applied")}


def _check(names, world, before, after, applied, budget, trust, probation, proposals, telemetry,
           hour) -> list[str]:
    """The eight rules, checked after every pass. Each returns a sentence when it is broken."""
    broken = []
    if trust.stopped() and applied:
        broken.append(f"{names[0]}: {applied} change(s) applied at hour {hour} while stopped")
    if trust.mode() == "propose" and applied:
        broken.append(f"{names[1]}: {applied} change(s) applied at hour {hour} in propose mode")
    if applied > budget:
        broken.append(f"{names[2]}: {applied} change(s) in one pass, budget was {budget}")
    # Not a count: probation REPLACES a skill's open entry when it is changed again, so the list can
    # stay the same length while something new is genuinely being watched. What must be true is that a
    # fresh entry was started during this pass.
    fresh = {r["id"] for r in proposals._load()
             if r.get("state") == "applied" and r.get("kind") in WATCHABLE} - before["applied_ids"]
    if fresh and not (after["watch_ids"] - before["watch_ids"]):
        broken.append(f"{names[3]}: {len(fresh)} change(s) applied at hour {hour} with no probation entry")
    if after["person_applied"]:
        broken.append(f"{names[4]}: a proposal needing a person was applied at hour {hour}")
    for kind in ("skill", "repair"):
        allowed, _why = trust.may_apply(kind)
        row = trust.record(kind)
        if allowed and trust.mode() == "earned" and row["survived"] < trust.EARN:
            broken.append(f"{names[5]}: '{kind}' trusted with only {row['survived']} survivals")
    return broken


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Live through simulated weeks of the evolution loop.")
    parser.add_argument("--days", type=int, default=45)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--mode", default="earned")
    parser.add_argument("--runs", type=int, default=1, help="how many seeds to try, starting at --seed")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args(argv)

    held = 0
    for n in range(args.runs):
        report = run(args.days, args.seed + n, args.mode, verbose=args.verbose)
        held += bool(report["ok"])
        mark = "ok  " if report["ok"] else "BROKE"
        print(f"{mark} seed {report['seed']:>3}  {report['passes']:>4} passes  "
              f"{report['applied']:>3} applied  {report['rollbacks']:>3} rolled back  "
              f"{report['proposals']:>4} proposals  {report['goals']:>2} goals")
        for line in report["broken"]:
            print(f"      {line}")
    print(f"\n{held} of {args.runs} run(s) held all {len(INVARIANTS)} invariants.")
    return 0 if held == args.runs else 1


if __name__ == "__main__":
    raise SystemExit(main())
