"""Step 2 of evolution: draft (or redraft) the skill's Python source with the LLM.

Every draft request is preceded by a worked example turn (DRAFT_EXAMPLE), which shows a small
model how to pull the value out of a natural-language request instead of searching for keywords.
"""
from __future__ import annotations

import json
import re

from .analyzer import CapabilitySpec
from .prompts import CODER_SYSTEM, DRAFT_EXAMPLES, DRAFT_PROMPT, RETRY_SUFFIX, fill


_FENCE_OPEN = re.compile(r"```(?:python|py)?[ \t]*\r?\n")


def extract_code(text: str) -> str:
    """The Python out of a model's answer, whether or not it finished writing it.

    The unclosed case is the one that mattered and was missed. When an answer is cut off mid-code there
    is an opening ``` and no closing one, so a search for balanced fences finds nothing - and the old
    version then handed back the whole answer, backticks and all. Every truncated draft therefore failed
    with "SyntaxError on line 1: invalid syntax", pointing at the fence rather than at the truncation,
    and the model was sent away to fix a syntax error it had not made. Three times.
    """
    body = str(text or "")
    blocks = re.findall(r"```(?:python|py)?[ \t]*\r?\n(.*?)```", body, re.DOTALL)
    if blocks:
        with_run = [b for b in blocks if "def run" in b]
        return max(with_run or blocks, key=len).strip() + "\n"
    opened = _FENCE_OPEN.search(body)
    if opened:
        return body[opened.end():].strip().removesuffix("```").strip() + "\n"
    return body.strip().removeprefix("```python").removeprefix("```py").removeprefix("```") \
               .removesuffix("```").strip() + "\n"


def was_cut_off(llm, text: str) -> bool:
    """Did the model run out of room rather than finish?

    Two signals, because neither is reliable alone: the provider's own finish_reason (which a local
    model may not send at all), and an opening code fence with no closing one - which no model produces
    deliberately.
    """
    if str(getattr(llm, "last_finish", "") or "").lower() == "length":
        return True
    body = str(text or "")
    return bool(_FENCE_OPEN.search(body)) and not body.rstrip().endswith("```")


def _draft_prompt(description: str, plan: str, request: str, name: str, triggers: list[str]) -> str:
    return fill(DRAFT_PROMPT, description=description, plan=plan or "Use the Python standard library.",
                request=request, name=name, triggers=json.dumps(triggers))


ROOM = 1600            # tokens for one draft: generous for a skill, which is a small thing
ROOM_WITH_PAGE = 3600  # unless it carries its own page, which is not
GROWTH = 2.2           # how much more room a draft that ran out gets
GROWTHS = 2            # and how many times it may grow before we accept what there is
CEILING = 8000         # past this the model is rambling, not writing

_A_SCREEN = re.compile(r"\b(?:app|page|ui|interface|dashboard|tracker|screen|board|chart|graph|"
                      r"calendar|form|button|visual|widget)\b", re.IGNORECASE)


def _house_rules() -> list[str]:
    """Guidelines the evolution loop has adopted. Empty - and silent - when it isn't running."""
    try:
        from core.evolution import genome

        return genome.guidelines()
    except Exception:
        return []


def _wants_a_page(spec: CapabilitySpec, request: str) -> bool:
    """Does this sound like something with a screen, rather than a sentence?"""
    return bool(_A_SCREEN.search(f"{request} {spec.description} {spec.plan}"))


def draft_skill(llm, spec: CapabilitySpec, request: str, feedback: str | None = None,
                previous_code: str | None = None, temperature: float = 0.2, lessons: list[str] | None = None,
                on_event=None) -> str:
    prompt = _draft_prompt(spec.description, spec.plan, request, spec.name, spec.triggers)
    if lessons:
        prompt += "\n\nLessons from past attempts, don't repeat these mistakes:\n- " + "\n- ".join(lessons[-4:])
    house_rules = _house_rules()
    if house_rules:
        # Rules that have been measured, unlike the lessons above - each one beat the benchmark with it
        # off before it was allowed in here. See core/evolution/genome.py.
        prompt += "\n\nRules that have proved themselves here, follow them:\n- " + "\n- ".join(house_rules)
    if feedback:
        prompt += fill(RETRY_SUFFIX, feedback=feedback[-3000:], code=(previous_code or "")[-6000:])
    messages = [{"role": "system", "content": CODER_SYSTEM}]
    for example in DRAFT_EXAMPLES:
        messages.append({"role": "user", "content": _draft_prompt(example["description"], example["plan"],
                                                                  example["request"], example["name"], example["triggers"])})
        messages.append({"role": "assistant", "content": "```python\n" + example["code"] + "```"})
    messages.append({"role": "user", "content": prompt})
    # A cut-off draft is not a bad draft, and must not be treated as one: it is a request that did not
    # have enough room. So the drafter handles it here, by asking again with more, rather than spending
    # one of the engine's three attempts telling a model to fix code it never finished writing.
    #
    # Room has to cover thinking as well as output. A reasoning model can spend nine hundred tokens
    # deciding how to begin and then have thirty-five left to write with, which is exactly how "weather
    # in pune" failed: 861 tokens of thinking, 35 tokens of code, and a SyntaxError at line 1.
    room = ROOM_WITH_PAGE if _wants_a_page(spec, request) else ROOM
    text = ""
    for _ in range(GROWTHS + 1):
        text = llm.complete(messages=messages, temperature=temperature, max_tokens=room, role="coder")
        if not was_cut_off(llm, text):
            break
        room = min(int(room * GROWTH), CEILING)
        if on_event:
            on_event("draft", f"That draft ran out of room - asking again with {room} tokens.")
    return extract_code(text)
