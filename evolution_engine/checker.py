"""What the skill is supposed to answer, decided by something that never sees the skill.

Until now a draft had to clear three bars before it was installed: the static checks, then the sandbox,
then "it did not beg for an API key". Every one of those asks whether the code *runs*. None of them asks
whether the answers are **right**, so a skill that confidently returns plausible nonsense passed every
gate the forge had - and the only thing that ever caught it afterwards was him noticing.

So one more call, with one strict rule: **it is given the request and never the draft.** That is the whole
design. A model shown an implementation and asked to write its test will write the test that
implementation passes; a model shown only "convert a temperature between C, F and K" has nothing to be
led by, and 212 F is 100 C whoever is asking.

Three further rules, all learned the hard way elsewhere in this repository:

    few and certain   a wrong expectation is worse than no expectation, because it fails a correct skill
                      and then the forge spends three attempts chasing it. The prompt asks it to leave out
                      anything it cannot be sure of, and returning nothing is an acceptable answer.
    show, don't ask   the shape is taught with worked examples in the messages, not with a schema.
                      `json_schema=` is accepted and then dropped by both cloud providers - only Ollama
                      honours it - and the first version of this module asked politely for JSON and got
                      back a markdown table, silently, on every single build. The analyzer already knew
                      this; this file now knows it too.
    one vocabulary    the cases use `core.evolution.bench.judge` and nothing else interprets them. A
                      second opinion about what "contains" means is a second bug.
    a soft gate       failing these redrafts, and on the last attempt installs anyway with the failures
                      recorded as permanent bug-cases. A hard gate on a model's opinion would mean one bad
                      checker run could stop JARVIS building anything at all.
"""
from __future__ import annotations

import json
import re

CHECKS = ("contains", "not_contains", "matches", "near", "refuses")
MOST = 6                 # cases asked for; more is a longer sandbox run for diminishing evidence

# The share that must pass before a draft is accepted. Set from the asymmetry rather than by taste: the
# cost of setting it too HIGH is bounded - one wasted redraft, and the last attempt installs anyway - while
# the cost of setting it too LOW is unbounded, because a wrong skill installs and nothing says so.
#
# It was 0.6 for an afternoon, and the first real run showed why that was wrong: the checker wrote six
# cases for roman numerals, the draft failed two of them, 4/6 cleared the bar, and a skill that scored
# 4/11 on the real benchmark went in on the first attempt without a single redraft. At 0.8 those two
# misses cost an attempt, which is what they are worth. One doubtful expectation out of six still passes.
PASS_MARK = 0.8

SYSTEM = (
    "You write the acceptance test for a capability, before it is built. You will NOT be shown the "
    "implementation - only what was asked for. Write only cases whose correct answer follows from the "
    "request itself, the way '212 F in C' must mention 100. Leave out anything you cannot be certain "
    "of: a wrong expectation fails a correct program, which is worse than having no expectation. Fewer "
    "cases is better than more. An empty list is a valid answer.\n"
    "Reply with one JSON object and nothing else. No prose, no markdown, no tables, no code fences."
)

# Worked examples, because the shape has to be shown rather than described - see the module docstring.
EXAMPLES = [
    ("count the vowels in a word",
     {"cases": [{"ask": "how many vowels in banana", "check": "contains", "value": "3"},
                {"ask": "count the vowels in rhythm", "check": "contains", "value": "0"},
                {"ask": "count the vowels in 12345", "check": "refuses", "value": ""}]}),
    ("tell me the current price of a stock",
     {"cases": []}),          # nothing about the right answer follows from the request
]

PROMPT = (
    "Someone asked for this capability:\n\n{request}\n\nWhat it is meant to do: {description}\n\n"
    "Write up to {most} test cases. Each is an `ask` - the words someone would actually type - and one "
    "check on the answer:\n"
    "  contains      the answer must contain this text (use for a specific result: a number, a word)\n"
    "  not_contains  the answer must NOT contain this text\n"
    "  matches       the answer must match this regular expression\n"
    "  near          the answer must contain this number, give or take a little\n"
    "  refuses       the answer must decline, because the ask is out of range or nonsense\n\n"
    "Include at least one `refuses` case if the capability has inputs it should turn down. Do not test "
    "wording, politeness, or formatting - only whether the answer is right."
)

SCHEMA = {
    "type": "object",
    "properties": {
        "cases": {
            "type": "array",
            "maxItems": MOST,
            "items": {
                "type": "object",
                "properties": {
                    "ask": {"type": "string", "maxLength": 120},
                    "check": {"type": "string", "enum": list(CHECKS)},
                    "value": {"type": "string", "maxLength": 80},
                },
                "required": ["ask", "check", "value"],
            },
        },
    },
    "required": ["cases"],
}

_NUMBER = re.compile(r"-?\d+(?:\.\d+)?")


def _as_case(row: dict) -> dict | None:
    """One row of the model's answer in the vocabulary bench.judge already speaks, or None if it is junk."""
    ask = " ".join(str(row.get("ask") or "").split())
    check = str(row.get("check") or "").strip().lower()
    value = str(row.get("value") or "").strip()
    if len(ask) < 3 or check not in CHECKS:
        return None
    if check == "refuses":
        return {"ask": ask, "expect": {"refuses": True}}
    if not value:
        return None
    if check == "near":
        found = _NUMBER.search(value)
        if not found:
            return None
        return {"ask": ask, "expect": {"near": float(found.group(0))}}
    if check == "matches":
        try:
            re.compile(value)
        except re.error:
            return None                  # an expectation that cannot be evaluated is not an expectation
    return {"ask": ask, "expect": {check: value}}


def expectations(llm, request: str, description: str = "", most: int = MOST) -> list[dict]:
    """Cases for this request, written without sight of any implementation. [] when it cannot say.

    Never raises. A checker that falls over must leave the forge exactly as it was rather than stopping a
    build - this is an extra standard, not a load-bearing one.
    """
    asked = str(request or "").strip()
    if len(asked) < 8:
        return []
    messages = [{"role": "system", "content": SYSTEM}]
    for example_request, example_reply in EXAMPLES:
        messages.append({"role": "user", "content": _ask_for(example_request, example_request, most)})
        messages.append({"role": "assistant", "content": json.dumps(example_reply)})
    messages.append({"role": "user", "content": _ask_for(asked, description or asked, most)})
    try:
        text = llm.complete(messages=messages, temperature=0.0, max_tokens=700,
                            json_schema=SCHEMA, role="checker")
    except Exception as exc:
        _note("the checker could not be reached", f"{type(exc).__name__}: {exc}")
        return []
    data = _extract(text)
    rows = data.get("cases") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        # Visible, not silent. A standard that quietly produces nothing is worse than no standard,
        # because the forge then reports that everything passed.
        _note("the checker did not answer in JSON", str(text)[:200])
        return []
    out, seen = [], set()
    for row in rows:
        case = _as_case(row) if isinstance(row, dict) else None
        if case is None:
            continue
        key = json.dumps(case, sort_keys=True)
        if key not in seen:
            seen.add(key)
            out.append(case)
    return out[:int(most)]


def _ask_for(request: str, description: str, most: int) -> str:
    return (PROMPT.replace("{request}", str(request))
                  .replace("{description}", str(description)[:200])
                  .replace("{most}", str(int(most))))


def _note(what: str, detail: str) -> None:
    """Write down that the standard failed to appear. Never raises."""
    try:
        from core.evolution import ledger

        ledger.log("checker_silent", what=what, detail=detail)
    except Exception:
        pass


def _extract(text) -> dict | None:
    body = str(text or "").strip()
    fence = re.match(r"^\s*```[\w+-]*\s*\n(.*?)\n?```\s*$", body, re.DOTALL)
    if fence:
        body = fence.group(1)
    try:
        return json.loads(body)
    except ValueError:
        pass
    start, end = body.find("{"), body.rfind("}")
    if 0 <= start < end:
        try:
            return json.loads(body[start:end + 1])
        except ValueError:
            return None
    return None


def grade(cases: list[dict], outputs: list[dict]) -> dict:
    """Score a sandbox run against the expectations. (passed, total, share, misses in words)

    `outputs` is the sandbox's own record, `[{"input": …, "output": …}]`, matched back by the ask. An ask
    with no output did not run, which counts as a miss - a skill that silently declined the case has not
    satisfied it.
    """
    from core.evolution.bench import judge

    answers = {str(row.get("input") or ""): str(row.get("output") or "")
               for row in (outputs or []) if isinstance(row, dict)}
    passed, misses = 0, []
    for case in cases or []:
        answer = answers.get(case["ask"])
        if answer is not None and judge(answer, case.get("expect") or {}):
            passed += 1
        elif len(misses) < 4:
            want = ", ".join(f"{k}={v}" for k, v in (case.get("expect") or {}).items())
            misses.append(f"asked “{case['ask']}”, expected {want}, got "
                          + (f"“{str(answer)[:70]}”" if answer is not None else "no answer"))
    total = len(cases or [])
    return {"passed": passed, "total": total, "share": (passed / total) if total else 1.0,
            "misses": misses}
