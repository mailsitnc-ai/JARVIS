"""The ways JARVIS finds out it needs to change, without being told.

Until now it improved when asked. These are the moments it can notice by itself:

    it crashed            a skill raised, repeatedly. The least ambiguous signal there is.
    nothing could do it   you asked for something and got "I couldn't build that".
    it said it couldn't   it answered, in words, that it was unable. The softest signal, and the one
                          that must never act on its own - "I can't send money" is correct, and a
                          system that forges a skill every time it declines something will eventually
                          build the one thing it was right to refuse.
    you corrected it      "no, I meant...", "that's wrong". You are the only oracle that is never
                          mistaken about what you wanted, so this is the strongest signal of the four.

    you were served badly  not one turn but a fortnight of them: corrections, crashes, repeats and
                          requests that fell through, counted up. The only signal here that is about
                          being a good assistant rather than about one broken function.
    you stopped asking     the hardest one, because it is made of things that did NOT happen. A skill
                          that has gone quiet while everything else held up is a verdict nobody typed.

The first four are regexes over text that already exists. Nothing in them costs a model call, because
they run on every single turn and a loop that taxes every request to watch for rare events is a loop
that gets switched off. The fifth reads a local file and runs on the maintenance pass, not the turn.
"""
from __future__ import annotations

import re

from . import proposals, service, telemetry

# It answered, but what it said was "no". Narrow on purpose: this is the signal that must not fire
# loosely, because acting on it means building something in response to a refusal.
# "I'm" is "I am", and the contraction is the form it actually uses - matching only the long form
# missed "I'm not able to send money", which is the exact sentence this is here to catch.
_I_AM = r"I(?:'m|\s+am)"
SAID_IT_COULDNT = re.compile(
    r"\bI\s+(?:can'?t|cannot|don'?t\s+(?:know\s+how|have\s+a\s+way))\b"
    rf"|\b{_I_AM}\s+(?:not\s+able|unable)\b"
    r"|\bI\s+(?:haven'?t|do\s+not\s+have)\s+(?:a\s+)?(?:skill|way|means)\b"
    r"|\bI\s+couldn'?t\s+build\s+that\b|\bthat'?s\s+beyond\s+(?:me|what\s+I)\b",
    re.IGNORECASE)

# You telling it that it got the last one wrong.
A_CORRECTION = re.compile(
    r"^\s*(?:no+[,.! ]|nope\b|wrong\b|that(?:'?s|\s+(?:is|was))\s+(?:wrong|not\s+right|not\s+what)|"
    r"not\s+(?:what\s+I|like\s+that|that)\b|I\s+said\b|I\s+meant\b|that\s+didn'?t\s+work\b|"
    r"it\s+(?:didn'?t|did\s+not)\s+work\b|try\s+again\b|do\s+it\s+(?:properly|again|right))",
    re.IGNORECASE)

# Routes that mean nothing was delivered. Kept in step with core/gaps.py on purpose.
NOTHING_DELIVERED = ("evolution-failed", "no-skill")

TROUBLE = 0.3        # how much trouble a skill must be in before a repair is proposed
LEAST_RUNS = 4       # ... over at least this many runs, so one bad afternoon is not a verdict


def is_correction(text: str) -> bool:
    return bool(A_CORRECTION.search(str(text or "").strip()))


def said_it_couldnt(text: str) -> bool:
    return bool(SAID_IT_COULDNT.search(str(text or "")))


def from_crashes(least_runs: int = LEAST_RUNS, trouble: float = TROUBLE) -> list[dict]:
    """Skills that are failing often enough to be worth repairing."""
    raised = []
    for row in telemetry.worst(limit=5, least_runs=least_runs):
        if row["trouble"] < trouble or not row["crashes"]:
            continue
        inputs = telemetry.crash_inputs(row["skill"], 3)
        raised.append(proposals.propose(
            "repair", row["skill"],
            f"it has crashed {row['crashes']} time(s) in its last {row['runs']} runs",
            evidence=inputs))
    return raised


def from_gaps(found: list[dict]) -> list[dict]:
    """Things you asked for that nothing could do. core/gaps.py has already grouped the phrasings."""
    raised = []
    for gap in found or []:
        raised.append(proposals.propose(
            "skill", gap["asked"][:60],
            f"you asked {gap['times']} time(s) and got nothing",
            evidence=list(gap.get("phrasings") or [])[:3], request=gap["asked"]))
    return raised


def from_service(now: float | None = None) -> list[dict]:
    """A fortnight of being unhelpful, aimed at whatever is collecting the blame.

    The reading on its own is a number and not a thing to do, so this only raises something when it can
    also say where the trouble is coming from. A score that fell with the corrections spread evenly over
    nine skills is a sentence for you to read, not a repair for it to attempt.

    It is also the one trigger that will not fire on thin evidence: under service.LEAST_TURNS turns,
    `accept` says yes to everything and nothing is raised.
    """
    reading = service.reading(now=now)
    ok, why = service.accept(reading, service.load_baseline())
    if ok:
        return []
    raised = []
    for row in service.by_skill(now=now)[:2]:
        if row["trouble"] < TROUBLE or not (row["corrected"] or row["crashed"]):
            continue
        raised.append(proposals.propose(
            "repair", row["skill"],
            f"{why}, and '{row['skill']}' collected {row['corrected']} correction(s) and "
            f"{row['crashed']} crash(es) of it in {row['turns']} runs",
            evidence=service.worst_asks(now=now, limit=3), now=now))
    if not raised:
        # It got worse and no one skill is to blame. That is a thing to say, not a thing to fix.
        raised.append(proposals.propose("investigate", "how well it serves you", why,
                                        evidence=[f"{k}: {v}" for k, v in reading["counts"].items()],
                                        needs_person=True, now=now))
    return raised


def from_silence(now: float | None = None) -> list[dict]:
    """What stopped happening. The one signal that is not in anything anybody said.

    Two different findings, and they must not be confused. A skill that went quiet while JARVIS stayed
    busy is evidence about the skill, so it gets a proposal with a target. Everything going quiet at once
    is evidence about his week, and the only honest response to that is a question - which is why it is
    raised as something needing a person and never as something to fix.
    """
    raised = []
    for row in service.abandoned(now=now):
        # Quiet is ambiguous on purpose: it could be finished with, or it could be bad. Asking is the
        # correct response to an ambiguous signal, so these always need a person.
        raised.append(proposals.propose(
            "quiet", row["skill"], row["why"],
            evidence=[f"used {row['was']} time(s) before, {row['now']} since"],
            needs_person=True, now=now))
    use = service.engagement(now=now)
    if use["fell"]:
        raised.append(proposals.propose(
            "investigate", "you are asking me less", use["why"],
            evidence=[f"{use['now']} a day now, {use['before']} a day before"],
            needs_person=True, now=now))
    return raised


def notice(request: str, answer: str, *, skill: str = "", route: str = "", crashed: bool = False,
           previous: dict | None = None) -> list[dict]:
    """Watch one turn as it happens. Returns any proposals raised - usually none.

    `previous` is the turn before this one ({"request", "answer", "skill"}), so a correction can be
    attached to whatever actually answered.
    """
    raised = []
    before = previous or {}

    # Every turn goes in the service log, good or bad. The score is made of the ordinary ones too - a
    # record of only the failures can tell you how many there were but never what share of the day.
    try:
        service.watch(request, answer, skill=skill, route=route, crashed=crashed)
    except Exception:
        pass

    if is_correction(request):
        try:
            service.correct_last()
        except Exception:
            pass
        if before.get("skill"):
            _keep_the_correction(before)
            raised.append(proposals.propose(
                "repair", str(before["skill"]),
                "you told it that answer was wrong",
                evidence=[f"asked: {str(before.get('request') or '')[:90]}",
                          f"said: {str(before.get('answer') or '')[:90]}",
                          f"you: {str(request)[:90]}"],
                request=str(before.get("request") or "")))

    if route in NOTHING_DELIVERED:
        raised.append(proposals.propose(
            "skill", str(request)[:60], "nothing here could do that",
            evidence=[str(answer)[:120]], request=str(request)))

    elif said_it_couldnt(answer):
        # Needs a person, always. The sentence may be exactly right, and the one thing worse than not
        # noticing a gap is building a skill because it correctly declined to do something.
        raised.append(proposals.propose(
            "skill", str(request)[:60], "it answered that it couldn't - worth a look, not a build",
            evidence=[str(answer)[:160]], needs_person=True, request=str(request)))

    return raised


def _keep_the_correction(before: dict) -> None:
    """Turn "no, that's wrong" into a case the benchmark will check from now on.

    Without this the correction improves one skill once and teaches the benchmark nothing, so the next
    repair of the next skill is free to make the same mistake again. With it, the input you corrected is
    permanently in the suite - and the answer you rejected is permanently a failure.
    """
    try:
        from . import cases

        asked = str(before.get("request") or "")
        if asked:
            cases.remember_correction(asked, asked, str(before.get("answer") or ""))
    except Exception:
        pass
