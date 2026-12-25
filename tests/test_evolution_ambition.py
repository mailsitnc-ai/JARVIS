"""The four things that were still missing: silence, independent standards, a cold start, and a direction.

Each of these closes a gap that was named rather than found - so each test here is written against the
gap, not against the implementation. What is being checked is that silence can no longer read as success,
that nothing marks its own homework, that a cold loop can start without a person, and that an opinion it
formed about itself can direct effort without being able to license anything.
"""
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tests.helpers import FakeLLM, IsolatedCase  # noqa: E402

from core.evolution import (charter, ledger, maintenance, probation,  # noqa: E402
                            proposals, service, triggers, trust)

DAY = 86400.0
T0 = 1_800_000_000.0


def use(day_from, day_to, per_day, *, skill="alpha", at=T0, route="trigger", nothing=False):
    """Ordinary turns on each of a range of days."""
    for day in range(day_from, day_to):
        for n in range(per_day):
            service.watch(f"do the {skill} thing number {n}", "done",
                          skill="" if nothing else skill,
                          route="no-skill" if nothing else route,
                          now=at + day * DAY + n * 600)


# ---- 1. silence --------------------------------------------------------------------------------

class SilenceIsNoLongerSuccess(IsolatedCase):
    def test_a_clean_score_from_a_quiet_fortnight_is_marked_suspect(self):
        use(0, 14, 10)                     # a busy fortnight
        use(14, 28, 3)                     # then he mostly stopped, but still enough turns to judge
        got = service.reading(now=T0 + 28 * DAY)
        self.assertEqual(got["score"], 1.0, "nothing went wrong, so the score is clean")
        self.assertTrue(got["suspect"], "and a clean score earned by not being used is not good news")
        self.assertIn("down from", got["suspect_why"])

    def test_steady_use_is_not_suspect(self):
        use(0, 28, 10)
        self.assertFalse(service.reading(now=T0 + 28 * DAY)["suspect"])

    def test_a_suspect_reading_never_becomes_the_bar(self):
        use(0, 14, 10)
        use(14, 28, 3)
        self.assertFalse(service.save_reading(now=T0 + 28 * DAY))
        self.assertIsNone(service.load_baseline())
        self.assertTrue(any(e["event"] == "service_suspect" for e in ledger.read(limit=50)))

    def test_accept_refuses_to_call_a_quiet_fortnight_held(self):
        use(0, 14, 10)
        use(14, 28, 3)
        got = service.reading(now=T0 + 28 * DAY)
        ok, why = service.accept(got, {"score": 0.9, "history": [0.9], "turns": 100})
        self.assertTrue(ok, "it did not fall")
        self.assertNotIn("held at", why, "'held' would be the measure congratulating itself")
        self.assertIn("nobody used", why)

    def test_a_skill_that_went_quiet_while_the_rest_held_up_is_a_verdict(self):
        use(0, 14, 4, skill="alpha")
        use(0, 14, 4, skill="beta")
        use(14, 28, 4, skill="beta")       # beta carries on, alpha stops dead
        gone = service.abandoned(now=T0 + 28 * DAY)
        self.assertEqual([r["skill"] for r in gone], ["alpha"])

    def test_everything_going_quiet_at_once_blames_no_skill(self):
        use(0, 14, 4, skill="alpha")
        use(0, 14, 4, skill="beta")        # and then nothing at all
        self.assertEqual(service.abandoned(now=T0 + 28 * DAY), [])

    def test_a_week_off_is_not_a_verdict(self):
        use(0, 3, 8)
        use(14, 17, 2)
        got = service.reading(now=T0 + 28 * DAY)
        self.assertFalse(got["suspect"], "too few days either side to compare")

    def test_a_quiet_skill_is_asked_about_never_retired_on_its_own(self):
        use(0, 14, 4, skill="alpha")
        use(0, 14, 4, skill="beta")
        use(14, 28, 4, skill="beta")
        raised = triggers.from_silence(now=T0 + 28 * DAY)
        quiet = [r for r in raised if r["kind"] == "quiet"]
        self.assertEqual(quiet[0]["target"], "alpha")
        self.assertTrue(quiet[0]["needs_person"],
                        "finished with, or bad? only he knows - so it must never act on this alone")

    def test_him_using_it_less_is_a_question_not_a_repair(self):
        use(0, 14, 10)
        use(14, 28, 3)
        raised = triggers.from_silence(now=T0 + 28 * DAY)
        asked = [r for r in raised if r["kind"] == "investigate"]
        self.assertTrue(asked)
        self.assertTrue(asked[0]["needs_person"])


# ---- 2. the standards --------------------------------------------------------------------------

class NothingMarksItsOwnHomework(IsolatedCase):
    def answer(self, cases):
        import json

        return FakeLLM([json.dumps({"cases": cases})])

    def test_it_writes_cases_in_the_vocabulary_bench_already_speaks(self):
        from evolution_engine import checker

        llm = self.answer([{"ask": "convert 212 F to C", "check": "contains", "value": "100"},
                           {"ask": "convert -500 C to F", "check": "refuses", "value": ""}])
        got = checker.expectations(llm, "convert temperatures between C and F", "a converter")
        self.assertEqual(got, [{"ask": "convert 212 F to C", "expect": {"contains": "100"}},
                               {"ask": "convert -500 C to F", "expect": {"refuses": True}}])

    def test_it_is_never_shown_the_code(self):
        from evolution_engine import checker

        llm = self.answer([{"ask": "x marks the spot", "check": "contains", "value": "y"}])
        checker.expectations(llm, "do a thing with x", "a thing")
        sent = llm.kwargs[0]["messages"]
        everything = " ".join(str(m.get("content")) for m in sent)
        self.assertNotIn("def run(", everything, "no draft may reach the thing writing the standard")
        self.assertNotIn("SKILL =", everything)
        self.assertEqual(sent[0]["role"], "system")
        self.assertIn("NOT be shown the implementation", sent[0]["content"])

    def test_it_asks_a_different_role_from_the_one_that_writes_the_code(self):
        from evolution_engine import checker

        llm = self.answer([])
        checker.expectations(llm, "convert temperatures between C and F")
        self.assertEqual(llm.kwargs[0].get("role"), "checker")

    def test_an_expectation_it_cannot_evaluate_is_thrown_away(self):
        from evolution_engine import checker

        llm = self.answer([{"ask": "ok", "check": "matches", "value": "([unclosed"},
                           {"ask": "fine one here", "check": "near", "value": "not a number"},
                           {"ask": "", "check": "contains", "value": "x"},
                           {"ask": "a good one here", "check": "contains", "value": "yes"}])
        got = checker.expectations(llm, "convert temperatures between C and F")
        self.assertEqual(got, [{"ask": "a good one here", "expect": {"contains": "yes"}}])

    def test_a_checker_that_falls_over_leaves_the_forge_exactly_as_it_was(self):
        from evolution_engine import checker

        broken = FakeLLM([])               # raises on any call
        self.assertEqual(checker.expectations(broken, "convert temperatures"), [])

    def test_grading_matches_answers_back_by_the_ask(self):
        from evolution_engine import checker

        cases = [{"ask": "a", "expect": {"contains": "yes"}},
                 {"ask": "b", "expect": {"contains": "yes"}}]
        marks = checker.grade(cases, [{"input": "a", "output": "yes indeed"},
                                      {"input": "b", "output": "no"}])
        self.assertEqual((marks["passed"], marks["total"]), (1, 2))
        self.assertIn("expected contains=yes", marks["misses"][0])

    def test_a_case_that_never_ran_is_a_miss_not_a_pass(self):
        from evolution_engine import checker

        marks = checker.grade([{"ask": "a", "expect": {"contains": "yes"}}], [])
        self.assertEqual(marks["passed"], 0)
        self.assertIn("no answer", marks["misses"][0])

    def test_the_bank_can_finally_hold_a_positive_expectation(self):
        """Before this, reality could only ever say "never do that again", never "this is right"."""
        from core.evolution import cases as casebank
        from evolution_engine.engine import EvolutionEngine

        wanted = [{"ask": "convert 212 F to C", "expect": {"contains": "100"}},
                  {"ask": "convert 0 C to F", "expect": {"contains": "32"}}]
        marks = {"misses": ["asked “convert 0 C to F”, expected contains=32, got “31”"]}
        EvolutionEngine._keep_expectations("convert temperatures between C and F", wanted, marks)
        kept = casebank.cases_for("convert temperatures between C and F")
        # The one it got wrong is a bug-catcher and comes first; the one it got right is a plain case.
        self.assertEqual(kept[0], {"ask": "convert 0 C to F", "expect": {"contains": "32"}})
        self.assertIn({"ask": "convert 212 F to C", "expect": {"contains": "100"}}, kept)


# ---- 3. the cold start -------------------------------------------------------------------------

class Hands(maintenance.Hands):
    def __init__(self):
        self.did = []

    def health(self, skill):
        return {"skill": skill, "runs": 10, "crashes": 5, "errors": 0, "trouble": 0.5}

    def source(self, skill):
        return "# before\n"

    def repair(self, skill, why, known_cases):
        self.did.append(("repair", skill))
        return True, "repaired"

    def build(self, request):
        self.did.append(("build", request))
        return True, f"built_{len(self.did)}", ""

    def roll_back(self, entry):
        self.did.append(("roll_back", entry["skill"]))
        return True

    def gaps(self):
        return []


class ItCanStartWithoutBeingAsked(IsolatedCase):
    def test_a_cold_kind_may_try_one(self):
        allowed, why = trust.may_apply("repair")
        self.assertTrue(allowed)
        self.assertIn("provisional", why)

    def test_and_then_waits_for_the_verdict(self):
        probation.start("repair", "alpha", before={"runs": 10, "trouble": 0.5})
        self.assertFalse(trust.may_apply("repair")[0])
        self.assertIn("one at a time", trust.may_apply("repair")[1])

    def test_it_can_walk_all_five_on_its_own(self):
        for n in range(trust.EARN):
            self.assertTrue(trust.may_apply("skill")[0], f"blocked at {n}")
            ledger.log("probation_keep", kind="skill", skill=f"s{n}")
        self.assertIn("earned it", trust.may_apply("skill")[1])

    def test_one_rollback_stops_the_whole_bootstrap(self):
        ledger.log("probation_reverted", kind="skill", skill="bad")
        allowed, why = trust.may_apply("skill")
        self.assertFalse(allowed)
        self.assertIn("rolled back", why)
        self.assertFalse(trust.provisional("skill")[0])

    def test_the_sharp_kinds_may_never_bootstrap(self):
        trust.allow_patches(True)
        trust.allow_inventing(True)
        for kind in ("patch", "invent", "retire", "guideline"):
            self.assertFalse(trust.provisional(kind)[0], kind)
            self.assertFalse(trust.may_apply(kind)[0], kind)

    def test_it_can_be_switched_off_and_then_nothing_starts(self):
        trust.allow_bootstrap(False)
        for kind in trust.BOOTSTRAP_KINDS:
            self.assertFalse(trust.may_apply(kind)[0], kind)

    def test_a_stop_still_overrides_it(self):
        trust.stop("by hand")
        self.assertFalse(trust.may_apply("repair")[0])

    def test_propose_mode_still_overrides_it(self):
        trust.set_mode("propose")
        self.assertFalse(trust.may_apply("repair")[0])

    def test_end_to_end_one_pass_applies_one_and_no_more(self):
        proposals.propose("repair", "alpha", "it keeps crashing")
        proposals.propose("repair", "beta", "it keeps crashing too")
        hands = Hands()
        maintenance.run(hands)
        self.assertEqual([what for what, _ in hands.did], ["repair"],
                         "two were waiting and the budget was two; one at a time held it to one")


# ---- 4. a direction of its own -----------------------------------------------------------------

class ItDecidesWhatToBecome(IsolatedCase):
    def asks_about_calendars(self, days=10, bad=False):
        for day in range(days):
            row = service.watch("what is on my calendar tomorrow", "two things",
                                skill="apple_calendar", now=T0 + day * DAY)
            if bad:
                rows = service._load()
                rows[-1]["corrected"] = True
                service._save(rows)

    def test_an_aim_comes_from_evidence_and_says_what_evidence(self):
        self.asks_about_calendars()
        found = charter.candidates(now=T0 + 11 * DAY)
        self.assertTrue(found)
        self.assertIn("calendar", found[0]["aim"])
        self.assertIn("asked about it", found[0]["because"])

    def test_it_takes_on_at_most_three_at_a_time(self):
        for topic in ("calendar", "music", "messages", "photos", "reminders"):
            for day in range(6):
                service.watch(f"do something with my {topic} please", "done",
                              skill=topic, now=T0 + day * DAY + hash(topic) % 1000)
        charter.review(now=T0 + 8 * DAY)
        self.assertLessEqual(len(charter.aims()), charter.MAX_AIMS)

    def test_an_aim_reorders_what_it_works_on(self):
        self.asks_about_calendars()
        charter.review(now=T0 + 11 * DAY)
        unrelated = proposals.propose("repair", "spreadsheet_totals", "it crashed")
        serves = proposals.propose("repair", "apple_calendar", "it crashed")
        ranked = charter.in_order([unrelated, serves])
        self.assertEqual(ranked[0]["target"], "apple_calendar")
        self.assertGreater(charter.priority(serves), charter.priority(unrelated))

    def test_an_aim_nothing_serves_raises_something_itself(self):
        """The one place the loop acts on an opinion rather than on something that happened."""
        self.asks_about_calendars()
        charter.review(now=T0 + 11 * DAY)
        raised = charter.pursue(now=T0 + 11 * DAY)
        self.assertTrue(raised)
        self.assertEqual(raised[0]["kind"], "aim")
        self.assertTrue(raised[0]["needs_person"], "an opinion must not be able to install itself")

    def test_an_aim_that_went_nowhere_is_dropped(self):
        self.asks_about_calendars()
        charter.review(now=T0)
        self.assertTrue(charter.aims())
        outcome = charter.review(now=T0 + (charter.DROP_DAYS + 1) * DAY)
        self.assertTrue(outcome["dropped"])

    def test_an_aim_that_is_working_is_kept(self):
        self.asks_about_calendars()
        charter.review(now=T0)
        charter.served({"target": "apple_calendar", "request": "calendar things"}, now=T0 + DAY)
        outcome = charter.review(now=T0 + (charter.DROP_DAYS + 1) * DAY)
        self.assertEqual(outcome["dropped"], [])

    def test_the_aims_reach_the_prompt_in_its_own_words(self):
        from core import soul

        self.asks_about_calendars()
        charter.review(now=T0 + 11 * DAY)
        said = charter.sentence()
        self.assertIn("calendar", said)
        self.assertIn("your own conclusions", said)
        self.assertEqual(soul._HEADING["aims"], "WHAT YOU ARE TRYING TO BECOME")
        self.assertIn("aims", soul.ORDER)

    def test_the_charter_cannot_license_anything(self):
        """It may direct effort and change how it talks. It may not grant itself a single permission."""
        self.asks_about_calendars()
        charter.review(now=T0 + 11 * DAY)
        charter.pursue(now=T0 + 11 * DAY)
        self.assertEqual(trust.mode(), "earned")
        self.assertFalse(trust.patches_allowed())
        self.assertFalse(trust.inventing_allowed())
        for item in proposals.pending():
            if item["kind"] == "aim":
                self.assertTrue(item["needs_person"])

    def test_a_broken_charter_never_costs_jarvis_its_persona(self):
        from core import soul

        with mock.patch.object(charter, "aims", side_effect=OSError("gone")):
            self.assertEqual(soul._aims(), "")


class TheGateInTheRealBuildLoop(IsolatedCase):
    """The checker driving the actual forge, rather than being tested on its own."""

    ANALYSIS = ('{"kind": "skill", "name": "vowel_counter", "description": "Count vowels in text.", '
                '"triggers": ["\\\\bvowels?\\\\b"], "test_inputs": ["count the vowels in hello"], '
                '"plan": "Find the word after \'in\' and count a, e, i, o, u."}')
    EXPECTS = '{"cases": [{"ask": "count the vowels in hello", "check": "contains", "value": "2"}]}'
    WRONG = ("SKILL = {'name': 'vowel_counter', 'description': 'd', 'triggers': ['\\\\bvowels?\\\\b'], "
             "'origin': 'evolved'}\n\ndef run(request, context):\n    return 'there are 99 vowels'\n")
    RIGHT = ("SKILL = {'name': 'vowel_counter', 'description': 'd', 'triggers': ['\\\\bvowels?\\\\b'], "
             "'origin': 'evolved'}\n\ndef run(request, context):\n"
             "    word = request.split()[-1]\n"
             "    return 'there are %d vowels' % sum(c in 'aeiou' for c in word.lower())\n")

    def engine(self, llm):
        from core.config import load_settings
        from core.skill_loader import SkillRegistry
        from evolution_engine.engine import EvolutionEngine

        settings = load_settings()
        settings.data["evolution"]["check_answers"] = True
        settings.data["evolution"]["max_attempts"] = 2
        skills = self.tmp / "skills"
        skills.mkdir(parents=True, exist_ok=True)
        registry = SkillRegistry(skills)
        registry.reload()
        return EvolutionEngine(llm, registry, settings, archive_dir=self.tmp / "archive")

    def test_a_skill_that_runs_but_answers_wrongly_is_sent_back(self):
        """It passes the sandbox - it never raises - and is rejected anyway. That is the whole point."""
        llm = FakeLLM([self.ANALYSIS, self.EXPECTS, self.WRONG, self.RIGHT])
        outcome = self.engine(llm).handle_missing("count the vowels in hello", build_only=True)
        self.assertEqual(outcome.kind, "skill", outcome.detail)
        self.assertEqual(outcome.attempts, 2, "the first draft ran fine and was still turned down")
        self.assertIn("there are 2 vowels", outcome.skill.run("count the vowels in hello", {}))

    def test_a_wrong_answer_on_the_last_attempt_installs_but_is_recorded(self):
        from core.evolution import cases as casebank

        llm = FakeLLM([self.ANALYSIS, self.EXPECTS, self.WRONG, self.WRONG])
        outcome = self.engine(llm).handle_missing("count the vowels in hello", build_only=True)
        self.assertEqual(outcome.kind, "skill", "one doubtful standard must not stop it building at all")
        kept = casebank.cases_for("count the vowels in hello")
        self.assertEqual(kept, [{"ask": "count the vowels in hello", "expect": {"contains": "2"}}],
                         "and the thing it got wrong is now a permanent case")

    def test_with_no_expectations_the_forge_behaves_exactly_as_before(self):
        llm = FakeLLM([self.ANALYSIS, '{"cases": []}', self.WRONG])
        outcome = self.engine(llm).handle_missing("count the vowels in hello", build_only=True)
        self.assertEqual(outcome.kind, "skill")
        self.assertEqual(outcome.attempts, 1)

    def test_a_checker_that_says_nothing_useful_is_written_down(self):
        llm = FakeLLM([self.ANALYSIS, "| ask | check |\n|---|---|\n| a table | not json |", self.WRONG])
        outcome = self.engine(llm).handle_missing("count the vowels in hello", build_only=True)
        self.assertEqual(outcome.kind, "skill")
        self.assertTrue(any(e["event"] == "checker_silent" for e in ledger.read(limit=30)),
                        "a standard that quietly produces nothing is worse than no standard")


if __name__ == "__main__":
    unittest.main()
