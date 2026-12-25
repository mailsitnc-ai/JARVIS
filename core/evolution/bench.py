"""Can JARVIS still do the things it could do yesterday?

Every other safeguard in this repository asks "did this change work?" - the sandbox, the static checks,
the artifact checks. None of them asks "did this change make JARVIS worse?", and that is the question
that decides whether a system which edits itself improves or merely moves.

So: a handful of tasks, each one a request to build something, each with hidden cases it is scored on.
The forge never sees the cases. Everything happens in a scratch skills directory, so a benchmark run
cannot touch the skills you actually use. The score is compared against a rolling mean of the last few
runs rather than the best ever, because a model's output varies and a lucky afternoon must not turn
ordinary variance into a "regression" that blocks every future change.

A case is "ask this, expect that in the answer", not "call this function, expect that return value",
because JARVIS's skills answer in sentences. That measures the whole path - routing, the skill, and
whether the words that come out are actually right - rather than one function in the middle.
"""
from __future__ import annotations

import json
import re
import tempfile
import time
from pathlib import Path

NOISE = 0.05           # one or two cases in forty is variance, not a regression
LEARNED_NOISE = 0.15   # learned tasks are fewer and noisier, so a wider margin
HISTORY = 5            # how many runs the baseline is the mean of

# How many learned tasks a run includes. This is what lets the benchmark actually grow: it was fixed at
# three, which meant the case bank could fill up with everything JARVIS had ever got wrong and the
# benchmark would still only ever be three fixed tasks and three borrowed ones. A benchmark that cannot
# widen cannot become a finer instrument, and run-to-run variance on a handful of tasks is larger than
# any improvement worth detecting - so the width of the thing is the width of the gradient.
#
# It is bounded, because each task is a whole forge run of thirty to sixty seconds. At the ceiling a run
# is about ten minutes, which is fine weekly and would not be fine hourly.
LEARNED_FLOOR = 3
LEARNED_CEILING = 9


def _ask(ask, **expect):
    return {"ask": ask, "expect": expect}


# The fixed core. Pure logic, no network, no actions - so a run is deterministic and cheap to judge,
# and a failure means the forge got the thinking wrong rather than the weather being down.
TASKS: list[dict] = [
    {
        "id": "roman",
        "build": "convert roman numerals: a whole number from 1 to 3999 becomes the numeral, and a "
                 "numeral (any case) becomes the number. Anything else - IIII, IC, VX, 0, 4000, a "
                 "negative, or junk - must be refused with a message, not guessed at.",
        "cases": [
            _ask("convert 4 to roman", contains="IV"), _ask("convert 9 to roman", contains="IX"),
            _ask("convert 1994 to roman", contains="MCMXCIV"), _ask("convert 3999 to roman", contains="MMMCMXCIX"),
            _ask("convert 40 to roman", contains="XL"), _ask("what is MCMXCIV in numbers", contains="1994"),
            _ask("what is xlii in numbers", contains="42"),
            _ask("convert IIII to a number", refuses=True), _ask("convert 4000 to roman", refuses=True),
            _ask("convert -3 to roman", refuses=True), _ask("convert ABC to a number", refuses=True),
        ],
    },
    {
        "id": "temperature",
        "build": "convert a temperature between Celsius, Fahrenheit and Kelvin. Give the converted "
                 "number in the answer. Refuse a temperature below absolute zero, and refuse a unit it "
                 "does not know, with a message rather than a guess.",
        "cases": [
            _ask("convert 0 C to F", near=32), _ask("convert 212 F to C", near=100),
            _ask("convert 25 C to K", near=298.15), _ask("convert 0 K to C", near=-273.15),
            _ask("convert -40 C to F", near=-40), _ask("convert 37 C to F", near=98.6),
            _ask("convert -5 K to C", refuses=True), _ask("convert 1 X to C", refuses=True),
        ],
    },
    {
        "id": "days_between",
        "build": "say how many days there are between two dates given as YYYY-MM-DD. The answer is the "
                 "number of days, counted correctly across leap years, and the order of the two dates "
                 "must not matter. A date that does not exist must be refused with a message.",
        "cases": [
            _ask("how many days between 2026-01-01 and 2026-01-31", contains="30"),
            _ask("how many days between 2024-02-28 and 2024-03-01", contains="2"),
            _ask("how many days between 2023-02-28 and 2023-03-01", contains="1"),
            _ask("how many days between 2026-03-01 and 2026-01-01", contains="59"),
            _ask("how many days between 2020-01-01 and 2021-01-01", contains="366"),
            _ask("how many days between 2026-02-30 and 2026-03-01", refuses=True),
            _ask("how many days between banana and 2026-03-01", refuses=True),
        ],
    },
]

# Words an answer uses when it is declining rather than answering. Deliberately broad: the cost of
# reading a real refusal as an answer is a false regression, which is worse than a missed one.
_REFUSAL = re.compile(
    r"\b(?:can'?t|cannot|couldn'?t|unable|invalid|not\s+a\s+valid|not\s+valid|unknown|unrecognis|"
    r"unrecogniz|error|must\s+be|out\s+of\s+range|between\s+1\s+and|below\s+absolute\s+zero|"
    r"doesn'?t\s+exist|does\s+not\s+exist|no\s+such|sorry|refus|"
    # Asking for the input again IS a refusal, and the politest skills phrase it this way. Missing
    # these marked correct behaviour as failure, which is worse than not measuring at all: the first
    # run scored a skill 6/7 for an answer that was exactly right.
    r"please\s+(?:provide|give|specify|enter|use)|i\s+need\s+(?:a|two|the)|"
    r"expected\s+format|should\s+be\s+in\s+the\s+format)\b", re.IGNORECASE)
_NUMBER = re.compile(r"-?\d+(?:\.\d+)?")


def looks_like_refusal(answer: str) -> bool:
    return bool(_REFUSAL.search(str(answer or "")))


def judge(answer, expect: dict, crashed: bool = False) -> bool:
    """Did this answer satisfy the case? The only place a case's vocabulary is interpreted."""
    if expect.get("no_crash"):
        return not crashed
    if crashed:
        return False
    text = " ".join(str(answer or "").split())
    if expect.get("refuses"):
        return looks_like_refusal(text)
    if looks_like_refusal(text) and ("contains" in expect or "near" in expect):
        return False                       # it declined a question it was supposed to answer
    if "contains" in expect:
        return str(expect["contains"]).lower() in text.lower()
    if "not_contains" in expect:
        return str(expect["not_contains"]).lower() not in text.lower()
    if "matches" in expect:
        return bool(re.search(str(expect["matches"]), text, re.IGNORECASE))
    if "near" in expect:
        want, tol = float(expect["near"]), float(expect.get("tol", 0.05))
        return any(abs(float(found) - want) <= tol for found in _NUMBER.findall(text))
    return bool(text)


def _context(tmp: Path, name: str) -> dict:
    """What a benchmark skill is given. Nothing here may touch the real machine."""
    from ..actions import ActionBroker
    from ..oslayer import platform_key
    from ..skillstore import Store

    return {"dry_run": False, "actions": ActionBroker(dry_run=True), "platform": platform_key(),
            "llm": lambda *_a, **_kw: "", "run": lambda *_a, **_kw: "",
            "memory": [], "skills": [], "emit": lambda *_a, **_kw: None,
            "store": Store(tmp / "store", name), "focus": {}, "root": str(tmp)}


def score_skill(skill, cases: list[dict], tmp: Path) -> dict:
    """Run one forged skill against its hidden cases."""
    passed, failures = 0, []
    for case in cases:
        crashed, answer = False, ""
        try:
            answer = skill.run(case["ask"], _context(tmp, skill.name))
        except Exception as exc:
            crashed, answer = True, f"{type(exc).__name__}: {exc}"
        if judge(answer, case.get("expect") or {}, crashed):
            passed += 1
        elif len(failures) < 3:
            failures.append(f"{case['ask']} -> {str(answer)[:90]}")
    return {"passed": passed, "total": len(cases), "failures": failures}


def learned_width(known: int | None = None) -> int:
    """How many learned tasks this run should include, given how many are known.

    It grows with the case bank rather than being fixed, but never faster than half of it: a bank of four
    tasks is four things that happened to go wrong recently, and letting all four into a run that only has
    three fixed tasks would hand most of the score to the newest noise.
    """
    if known is None:
        from . import cases as casebank

        known = len(casebank.tasks())
    return max(LEARNED_FLOOR, min(LEARNED_CEILING, known // 2))


def run(llm, settings, tasks: list[dict] | None = None, learned_limit: int | None = None,
        source: str = "", emit=None, forge=None) -> dict:
    """Forge every task in a scratch directory and score it. Returns the result; saves nothing.

    `forge(request, directory) -> skill or None` can be supplied instead of the real one, so the scoring
    and the baseline arithmetic can be tested without spending four minutes and a model call on each
    run. The real forge is the default.
    """
    from evolution_engine.engine import EvolutionEngine

    from ..skill_loader import SkillRegistry
    from . import cases as casebank

    if tasks is None:
        width = learned_width() if learned_limit is None else int(learned_limit)
        tasks = TASKS + casebank.as_tasks(width)
    rows = []
    with tempfile.TemporaryDirectory(prefix="jarvis_bench_") as raw:
        tmp = Path(raw)
        (tmp / "skills").mkdir()
        for task in tasks:
            started = time.time()
            row = {"task": task["id"], "forged": False, "passed": 0,
                   "total": len(task["cases"]), "learned": bool(task.get("learned"))}
            if emit:
                emit("bench", f"Benchmark: {task['id']}...")
            try:
                if forge is not None:
                    skill = forge(task["build"], tmp / "skills")
                else:
                    registry = SkillRegistry(tmp / "skills")
                    registry.reload()
                    engine = EvolutionEngine(llm, registry, settings)
                    outcome = engine.handle_missing(task["build"], build_only=True)
                    skill = outcome.skill if outcome.kind == "skill" else None
                    if skill is None:
                        row["note"] = (outcome.detail or outcome.kind)[:160]
                if skill is not None:
                    row["forged"] = True
                    row.update(score_skill(skill, task["cases"], tmp))
                elif forge is not None:
                    row["note"] = "the forge produced nothing"
            except Exception as exc:
                row["note"] = f"{type(exc).__name__}: {exc}"[:160]
            row["secs"] = round(time.time() - started, 1)
            rows.append(row)

    core = [r for r in rows if not r["learned"]]
    learned = [r for r in rows if r["learned"]]
    core_total = sum(r["total"] for r in core) or 1
    learned_total = sum(r["total"] for r in learned)
    result = {"score": round(sum(r["passed"] for r in core) / core_total, 4),
              "learned_score": (round(sum(r["passed"] for r in learned) / learned_total, 4)
                                if learned_total else None),
              "rows": rows, "ts": time.time()}
    from . import ledger

    ledger.log("benchmark", source=source, score=result["score"], learned=result["learned_score"],
               rows=[{k: r.get(k) for k in ("task", "passed", "total", "learned", "note", "failures")}
                     for r in rows])
    return result


# ---- the baseline -------------------------------------------------------------------------------

def baseline_path() -> Path:
    from .ledger import home

    return home() / "benchmark.json"


def load_baseline() -> dict | None:
    try:
        data = json.loads(baseline_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def save_baseline(result: dict) -> bool:
    """Record a run. The baseline is the mean of the last few, not the best one ever.

    A run that forged nothing scores zero - that is a failure of the run, not a new low bar to clear,
    so it is refused rather than averaged in.
    """
    if not result.get("score"):
        return False
    old = load_baseline() or {}
    history = list(old.get("history") or ([old["score"]] if "score" in old else []))
    history = (history + [result["score"]])[-HISTORY:]
    learned_history = list(old.get("learned_history") or [])
    if result.get("learned_score") is not None:
        learned_history = (learned_history + [result["learned_score"]])[-HISTORY:]
    out = {**result, "history": history,
           "score": round(sum(history) / len(history), 4),
           "learned_history": learned_history,
           "learned_score": (round(sum(learned_history) / len(learned_history), 4)
                             if learned_history else None)}
    try:
        baseline_path().parent.mkdir(parents=True, exist_ok=True)
        baseline_path().write_text(json.dumps(out, indent=1, default=str), encoding="utf-8")
    except OSError:
        return False
    return True


def accept(new: dict, baseline: dict | None, tolerance: float = NOISE) -> tuple[bool, str]:
    """Is this result good enough to keep the change that produced it? (verdict, why)"""
    if baseline is None:
        return True, "no baseline yet - nothing to be worse than"
    if new["score"] + tolerance < baseline["score"]:
        return False, (f"the benchmark fell from {baseline['score']:.2f} to {new['score']:.2f}, "
                       f"further than run-to-run variance explains")
    fresh, before = new.get("learned_score"), baseline.get("learned_score")
    if fresh is not None and before is not None and fresh + LEARNED_NOISE < before:
        return False, (f"it still does the fixed tasks, but what it learned from your own requests "
                       f"fell from {before:.2f} to {fresh:.2f}")
    return True, f"benchmark held at {new['score']:.2f} (was {baseline['score']:.2f})"
