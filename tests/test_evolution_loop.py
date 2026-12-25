"""The closed loop: measure, change, keep or roll back, learn from the outcome.

What is tested here is the deciding, not the forging - every model call is replaced, because a test that
needs four minutes and a network is a test nobody runs.
"""
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tests.helpers import IsolatedCase  # noqa: E402

from core.evolution import (bench, cases, clock, ledger, maintenance, probation,  # noqa: E402
                            proposals, telemetry, triggers, trust)

TASK = {"id": "t", "build": "convert roman numerals",
        "cases": [{"ask": "convert 4 to roman", "expect": {"contains": "IV"}},
                  {"ask": "convert 4000 to roman", "expect": {"refuses": True}}]}


class Skill:
    """A forged skill, as the benchmark sees one."""

    name = "fake"
    origin = "evolved"

    def __init__(self, answer="IV", raises=False):
        self.answer, self.raises = answer, raises

    def run(self, ask, context):
        if self.raises:
            raise ValueError("boom")
        if "4000" in ask:                      # the case TASK expects to be refused
            return "I can't - the range is 1 to 3999."
        return self.answer


class LedgerTests(IsolatedCase):
    def test_what_goes_in_comes_back_newest_first(self):
        ledger.log("forged", skill="a")
        ledger.log("reverted", skill="b")
        self.assertEqual([e["event"] for e in ledger.read()], ["reverted", "forged"])

    def test_it_can_be_filtered_by_event(self):
        ledger.log("forged", skill="a")
        ledger.log("reverted", skill="b")
        self.assertEqual(len(ledger.read(event="forged")), 1)

    def test_a_field_called_kind_does_not_collide_with_the_event(self):
        """It did: log(kind, **fields) made `kind="repair"` a duplicate-argument TypeError."""
        ledger.log("probation_keep", kind="repair", skill="x")
        entry = ledger.read()[0]
        self.assertEqual((entry["event"], entry["kind"]), ("probation_keep", "repair"))

    def test_something_unserialisable_is_written_as_words_not_dropped(self):
        ledger.log("odd", thing=object())
        self.assertIn("object", str(ledger.read()[0]["thing"]))

    def test_pruning_drops_what_is_too_old(self):
        ledger.log("old")
        rows = ledger.path().read_text().splitlines()
        ledger.path().write_text(rows[0].replace('"at":', '"at": 1.0, "ignored":') + "\n")
        ledger.prune()
        self.assertEqual(ledger.read(), [])


class CaseBankTests(IsolatedCase):
    def test_the_same_request_in_different_words_is_the_same_task(self):
        cases.learn("Convert  ROMAN numerals", [{"ask": "x", "expect": {"contains": "y"}}])
        self.assertEqual(len(cases.cases_for("convert roman numerals")), 1)

    def test_bug_catching_cases_come_back_first(self):
        """A case that has never failed has never proved anything."""
        cases.learn("convert roman numerals", [{"ask": "ordinary", "expect": {"contains": "a"}}],
                    bug_cases=[{"ask": "the one that broke it", "expect": {"refuses": True}}])
        self.assertEqual(cases.cases_for("convert roman numerals")[0]["ask"], "the one that broke it")

    def test_the_same_case_twice_is_kept_once(self):
        case = [{"ask": "x", "expect": {"contains": "y"}}]
        cases.learn("convert roman numerals", case)
        cases.learn("convert roman numerals", case)
        self.assertEqual(len(cases.cases_for("convert roman numerals")), 1)

    def test_a_crash_becomes_a_permanent_must_not_crash_case(self):
        cases.remember_crash("convert roman numerals", "convert -3 to roman")
        kept = cases.cases_for("convert roman numerals")
        self.assertEqual(kept[0]["expect"], {"no_crash": True})

    def test_a_request_too_short_to_be_a_task_is_not_one(self):
        self.assertIsNone(cases.learn("hi", [{"ask": "x", "expect": {}}]))

    def test_nothing_learned_means_nothing_stored(self):
        self.assertIsNone(cases.learn("convert roman numerals", []))

    def test_the_task_cap_evicts_the_least_valuable(self):
        for i in range(cases.TASKS + 3):
            cases.learn(f"a request number {i} about things", [{"ask": f"{i}", "expect": {}}])
        cases.learn("the one that caught a bug here", [], bug_cases=[{"ask": "b", "expect": {}}])
        kept = cases.tasks()
        self.assertLessEqual(len(kept), cases.TASKS)
        self.assertTrue(any(r["bug_cases"] for r in kept), "a bug-catcher must survive the cap")

    def test_learned_tasks_arrive_in_benchmark_shape(self):
        cases.learn("convert roman numerals", [{"ask": "x", "expect": {"contains": "y"}}])
        task = cases.as_tasks()[0]
        self.assertTrue(task["learned"])
        self.assertEqual(task["build"], "convert roman numerals")
        self.assertTrue(task["cases"])


class JudgeTests(unittest.TestCase):
    """The benchmark's vocabulary. A wrong judge is worse than no benchmark."""

    def test_contains_is_not_case_sensitive(self):
        self.assertTrue(bench.judge("That is IV.", {"contains": "iv"}))

    def test_a_number_near_enough_counts(self):
        self.assertTrue(bench.judge("It is 32.0 F", {"near": 32}))
        self.assertFalse(bench.judge("It is 31.0 F", {"near": 32}))

    def test_declining_passes_a_case_that_wanted_a_refusal(self):
        self.assertTrue(bench.judge("I can't convert 4000 - the range is 1 to 3999.", {"refuses": True}))

    def test_asking_for_the_input_again_is_a_refusal(self):
        """The politest skills phrase it this way, and missing it marked right answers wrong: a skill
        scored 6/7 for an answer that was exactly correct."""
        self.assertTrue(bench.judge("Please provide two dates in YYYY-MM-DD format.", {"refuses": True}))

    def test_declining_fails_a_case_that_wanted_an_answer(self):
        self.assertFalse(bench.judge("I can't do that.", {"contains": "IV"}))

    def test_a_crash_fails_everything_except_no_crash(self):
        self.assertFalse(bench.judge("", {"contains": "x"}, crashed=True))
        self.assertFalse(bench.judge("", {"no_crash": True}, crashed=True))
        self.assertTrue(bench.judge("anything at all", {"no_crash": True}))

    def test_a_real_answer_is_not_mistaken_for_a_refusal(self):
        for answer in ("That is 212 degrees Fahrenheit.", "There are 30 days between them.", "MCMXCIV"):
            self.assertFalse(bench.looks_like_refusal(answer), answer)


class ScoringTests(IsolatedCase):
    def test_a_skill_that_answers_everything_scores_one(self):
        result = bench.run(None, None, tasks=[TASK], forge=lambda request, where: Skill())
        self.assertEqual(result["score"], 1.0)

    def test_a_forge_that_produces_nothing_scores_zero(self):
        """An engine that refuses to ship is not rewarded for being careful here."""
        result = bench.run(None, None, tasks=[TASK], forge=lambda request, where: None)
        self.assertEqual(result["score"], 0.0)
        self.assertIn("nothing", result["rows"][0]["note"])

    def test_a_crashing_skill_scores_zero_and_says_what_crashed(self):
        result = bench.run(None, None, tasks=[TASK], forge=lambda request, where: Skill(raises=True))
        self.assertEqual(result["score"], 0.0)
        self.assertIn("ValueError", result["rows"][0]["failures"][0])

    def test_learned_tasks_are_scored_apart_from_the_fixed_ones(self):
        learned = {**TASK, "id": "learned_x", "learned": True}
        result = bench.run(None, None, tasks=[TASK, learned], forge=lambda request, where: Skill())
        self.assertEqual(result["score"], 1.0)
        self.assertEqual(result["learned_score"], 1.0)

    def test_a_run_is_written_to_the_ledger(self):
        bench.run(None, None, tasks=[TASK], forge=lambda request, where: Skill())
        self.assertEqual(ledger.read(event="benchmark")[0]["score"], 1.0)


class BaselineTests(IsolatedCase):
    def test_the_baseline_is_the_mean_of_recent_runs_not_the_best_one(self):
        """A lucky 100% must not turn ordinary variance into a regression that blocks every change."""
        for score in (0.8, 1.0, 0.9):
            bench.save_baseline({"score": score, "learned_score": None, "rows": [], "ts": 0})
        self.assertAlmostEqual(bench.load_baseline()["score"], 0.9, places=3)

    def test_a_run_that_forged_nothing_is_not_a_new_bar(self):
        bench.save_baseline({"score": 0.9, "learned_score": None, "rows": [], "ts": 0})
        self.assertFalse(bench.save_baseline({"score": 0.0, "rows": [], "ts": 0}))
        self.assertEqual(bench.load_baseline()["score"], 0.9)

    def test_only_the_last_few_runs_count(self):
        for _ in range(bench.HISTORY + 4):
            bench.save_baseline({"score": 1.0, "learned_score": None, "rows": [], "ts": 0})
        self.assertEqual(len(bench.load_baseline()["history"]), bench.HISTORY)

    def test_a_small_drop_is_noise_and_a_big_one_is_a_regression(self):
        self.assertTrue(bench.accept({"score": 0.95}, {"score": 0.97})[0])
        self.assertFalse(bench.accept({"score": 0.70}, {"score": 0.97})[0])

    def test_with_no_baseline_anything_is_accepted(self):
        self.assertTrue(bench.accept({"score": 0.1}, None)[0])

    def test_the_fixed_tasks_holding_does_not_excuse_losing_what_it_learned(self):
        verdict, why = bench.accept({"score": 0.97, "learned_score": 0.4},
                                    {"score": 0.97, "learned_score": 0.95})
        self.assertFalse(verdict)
        self.assertIn("your own requests", why)


class TelemetryTests(IsolatedCase):
    def test_a_crash_and_a_polite_failure_are_not_weighed_the_same(self):
        """Treating them alike is how a system teaches itself to swallow errors."""
        telemetry.record("a", crashed=True, answer="KeyError: x")
        telemetry.record("b", answer="I couldn't work that out")
        self.assertGreater(telemetry.health("a")["trouble"], telemetry.health("b")["trouble"])

    def test_a_plain_answer_is_not_trouble(self):
        telemetry.record("a", answer="It is 26 degrees in Pune.")
        self.assertEqual(telemetry.health("a")["trouble"], 0.0)

    def test_an_error_dressed_as_a_sentence_is_still_an_error(self):
        telemetry.record("a", answer="Skill 'weather' failed: NameError: requests")
        self.assertEqual(telemetry.health("a")["errors"], 1)

    def test_the_inputs_that_crashed_it_are_kept(self):
        telemetry.record("a", request="weather in x", crashed=True)
        telemetry.record("a", request="weather in pune", answer="fine")
        self.assertEqual(telemetry.crash_inputs("a"), ["weather in x"])

    def test_a_skill_nobody_runs_is_idle_not_in_trouble(self):
        telemetry.record("a", crashed=True)
        self.assertEqual(telemetry.worst(least_runs=3), [])

    def test_only_the_last_few_runs_are_kept(self):
        for i in range(telemetry.KEEP + 10):
            telemetry.record("a", request=str(i))
        self.assertEqual(len(telemetry.runs("a")), telemetry.KEEP)

    def test_the_real_run_path_records_what_happened(self):
        from core.config import load_settings
        from core.orchestrator import Jarvis
        from tests.helpers import FakeLLM

        jarvis = Jarvis(load_settings(), llm=FakeLLM())
        skill = jarvis.registry.get("current_time")
        self.assertIsNotNone(skill, "current_time should be a built-in")
        jarvis._execute(skill, "what time is it")
        self.assertEqual(telemetry.health("current_time")["runs"], 1)


class ProbationTests(IsolatedCase):
    def watched(self, **before):
        return probation.start("repair", "weather", before=before or None, why="crashed a lot")

    def test_a_verdict_waits_until_there_is_something_to_judge(self):
        entry = self.watched(runs=10, trouble=0.5)
        what, _why = probation.verdict(entry, {"runs": 12, "trouble": 0.1}, entry["started"] + 60)
        self.assertEqual(what, "wait")

    def test_but_not_forever(self):
        entry = self.watched(runs=10, trouble=0.5)
        later = entry["started"] + (probation.WATCH_DAYS + 1) * 86400
        self.assertNotEqual(probation.verdict(entry, {"runs": 11, "trouble": 0.1}, later)[0], "wait")

    def test_a_change_that_made_things_worse_goes_back(self):
        entry = self.watched(runs=10, trouble=0.5)
        what, why = probation.verdict(entry, {"runs": 20, "trouble": 0.8}, entry["started"] + 60)
        self.assertEqual(what, "revert")
        self.assertIn("worse", why)

    def test_a_repair_that_did_not_help_is_kept_and_marked(self):
        """Reverting it restores something equally broken and loses the attempt."""
        entry = self.watched(runs=10, trouble=0.5)
        what, _why = probation.verdict(entry, {"runs": 20, "trouble": 0.5}, entry["started"] + 60)
        self.assertEqual(what, "ineffective")

    def test_a_repair_that_helped_is_kept(self):
        entry = self.watched(runs=10, trouble=0.5)
        self.assertEqual(probation.verdict(entry, {"runs": 20, "trouble": 0.1},
                                           entry["started"] + 60)[0], "keep")

    def test_a_brand_new_skill_is_judged_against_failing_outright(self):
        entry = probation.start("skill", "fresh", why="built on request")
        soon = entry["started"] + 60
        self.assertEqual(probation.verdict(entry, {"runs": 8, "trouble": 0.9}, soon)[0], "revert")
        self.assertEqual(probation.verdict(entry, {"runs": 8, "trouble": 0.0}, soon)[0], "keep")

    def test_a_sweep_rolls_back_and_says_so(self):
        entry = self.watched(runs=10, trouble=0.2)
        taken_back = []
        said = probation.sweep(lambda _s: {"runs": 30, "trouble": 0.9},
                               lambda e: taken_back.append(e["skill"]) or True,
                               entry["started"] + 60)
        self.assertEqual(taken_back, ["weather"])
        self.assertIn("Rolled back", said[0])
        self.assertEqual(probation.watching(), [])

    def test_a_rollback_that_fails_is_reported_not_swallowed(self):
        entry = self.watched(runs=10, trouble=0.2)
        said = probation.sweep(lambda _s: {"runs": 30, "trouble": 0.9},
                               lambda e: (_ for _ in ()).throw(OSError("read-only")),
                               entry["started"] + 60)
        self.assertIn("wouldn't", said[0])


class TrustTests(IsolatedCase):
    def test_it_starts_cautious(self):
        """Cold, it may try ONE change of a cheap kind - and then it must wait for the verdict.

        It used to be able to try nothing at all, which read as caution and was really a deadlock: a kind
        earned its licence by surviving probation, and nothing could reach probation without the licence.
        What makes the provisional licence cautious rather than reckless is the second assertion.
        """
        self.assertEqual(trust.mode(), "earned")
        allowed, why = trust.may_apply("repair")
        self.assertTrue(allowed)
        self.assertIn("provisional", why)

        probation.start("repair", "something", before={"runs": 10, "trouble": 0.5})
        blocked, why = trust.may_apply("repair")
        self.assertFalse(blocked)
        self.assertIn("one at a time", why)

    def test_a_rollback_takes_the_provisional_licence_too(self):
        ledger.log("probation_reverted", kind="repair", skill="bad")
        allowed, why = trust.may_apply("repair")
        self.assertFalse(allowed)
        self.assertIn("rolled back", why)

    def test_only_the_cheap_undoable_kinds_may_bootstrap(self):
        for kind in trust.BOOTSTRAP_KINDS:
            self.assertTrue(trust.provisional(kind)[0], kind)
        for kind in ("retire", "guideline", "invent", "patch"):
            self.assertFalse(trust.provisional(kind)[0], kind)

    def test_bootstrapping_can_be_switched_off_entirely(self):
        trust.allow_bootstrap(False)
        self.assertFalse(trust.may_apply("repair")[0])
        self.assertFalse(trust.may_apply("skill")[0])

    def test_a_provisional_run_can_walk_all_the_way_to_a_real_licence(self):
        """One at a time, five times, with no person involved - and then it is earned outright."""
        for i in range(trust.EARN):
            self.assertTrue(trust.may_apply("repair")[0], f"blocked at survival {i}")
            ledger.log("probation_keep", kind="repair", skill=f"s{i}")
        allowed, why = trust.may_apply("repair")
        self.assertTrue(allowed)
        self.assertIn("earned it", why)

    def test_a_kind_earns_its_licence_by_surviving(self):
        for i in range(trust.EARN):
            ledger.log("probation_keep", kind="repair", skill=f"s{i}")
        self.assertTrue(trust.may_apply("repair")[0])

    def test_and_loses_it_on_one_rollback(self):
        for i in range(trust.EARN):
            ledger.log("probation_keep", kind="repair", skill=f"s{i}")
        ledger.log("probation_reverted", kind="repair", skill="bad")
        allowed, why = trust.may_apply("repair")
        self.assertFalse(allowed)
        self.assertIn("rolled back", why)

    def test_trust_is_per_kind_not_shared(self):
        for i in range(trust.EARN):
            ledger.log("probation_keep", kind="repair", skill=f"s{i}")
        ledger.log("probation_reverted", kind="skill", skill="bad")
        self.assertIn("earned it", trust.may_apply("repair")[1])
        # 'skill' has a rollback against it; 'repair' having earned its licence does nothing for it.
        self.assertFalse(trust.may_apply("skill")[0])

    def test_changing_its_own_source_always_needs_a_separate_yes(self):
        trust.set_mode("auto")
        self.assertFalse(trust.may_apply("patch")[0])
        trust.allow_patches(True)
        self.assertTrue(trust.may_apply("patch")[0])

    def test_propose_mode_never_applies_anything_by_itself(self):
        trust.set_mode("propose")
        for i in range(trust.EARN * 2):
            ledger.log("probation_keep", kind="repair", skill=f"s{i}")
        self.assertFalse(trust.may_apply("repair")[0])

    def test_off_means_off(self):
        trust.set_mode("off")
        self.assertFalse(trust.may_apply("skill")[0])

    def test_the_stop_file_overrides_every_mode(self):
        trust.set_mode("auto")
        trust.allow_patches(True)
        trust.stop("because I said so")
        for kind in trust.KINDS:
            self.assertFalse(trust.may_apply(kind)[0], kind)
        trust.resume()
        self.assertTrue(trust.may_apply("skill")[0])

    def test_an_unknown_mode_is_refused_rather_than_accepted_quietly(self):
        with self.assertRaises(ValueError):
            trust.set_mode("whatever")

    def test_trust_is_derived_from_the_ledger_not_stored(self):
        """Trust that can be edited is not trust, it is a number."""
        for i in range(trust.EARN):
            ledger.log("probation_keep", kind="repair", skill=f"s{i}")
        self.assertEqual(trust.record("repair")["survived"], trust.EARN)
        self.assertNotIn("survived", trust._state())


class ProposalTests(IsolatedCase):
    def test_the_same_thing_twice_is_one_proposal_with_a_count(self):
        """A skill that crashes daily would otherwise fill the list with thirty copies of a sentence."""
        first = proposals.propose("repair", "weather", "crashed 4 times", evidence=["a"])
        again = proposals.propose("repair", "weather", "crashed 5 times", evidence=["b"])
        self.assertEqual(first["id"], again["id"])
        self.assertEqual(again["seen"], 2)
        self.assertEqual(again["evidence"], ["a", "b"])

    def test_different_things_are_different_proposals(self):
        proposals.propose("repair", "weather", "x")
        proposals.propose("repair", "calculator", "y")
        self.assertEqual(len(proposals.pending()), 2)

    def test_an_id_prefix_is_enough_to_find_one(self):
        made = proposals.propose("skill", "transcribe audio", "asked twice")
        self.assertEqual(proposals.get(made["id"][:4])["target"], "transcribe audio")

    def test_a_settled_proposal_leaves_the_queue(self):
        made = proposals.propose("skill", "x y z", "because")
        proposals.mark(made["id"], "rejected", "no")
        self.assertEqual(proposals.pending(), [])

    def test_an_unknown_state_is_refused(self):
        made = proposals.propose("skill", "x y z", "because")
        with self.assertRaises(ValueError):
            proposals.mark(made["id"], "whatever")

    def test_what_nobody_looks_at_goes_stale(self):
        made = proposals.propose("skill", "x y z", "because", now=time.time() - 40 * 86400)
        self.assertEqual(proposals.stale(30.0), 1)
        self.assertEqual(proposals.get(made["id"])["state"], "stale")


class TriggerTests(IsolatedCase):
    def test_being_told_it_was_wrong_proposes_repairing_what_answered(self):
        """You are the only oracle that is never mistaken about what you wanted."""
        raised = triggers.notice("no, that's wrong", "Sorry.",
                                 previous={"skill": "temperature_converter",
                                           "request": "convert 100 c", "answer": "212 K"})
        self.assertEqual((raised[0]["kind"], raised[0]["target"]), ("repair", "temperature_converter"))

    def test_a_correction_with_nothing_before_it_proposes_nothing(self):
        self.assertEqual(triggers.notice("no, that's wrong", "Sorry."), [])

    def test_a_request_nothing_could_handle_proposes_building_it(self):
        raised = triggers.notice("transcribe this audio", "I couldn't build that capability yet.",
                                 route="evolution-failed")
        self.assertEqual(raised[0]["kind"], "skill")
        self.assertFalse(raised[0]["needs_person"])

    def test_saying_it_cannot_always_needs_a_person(self):
        """The one thing worse than missing a gap is forging a skill because it was right to refuse."""
        raised = triggers.notice("send money to bob", "I can't do that, sir.", route="chat")
        self.assertEqual(raised[0]["kind"], "skill")
        self.assertTrue(raised[0]["needs_person"])

    def test_an_ordinary_exchange_proposes_nothing(self):
        self.assertEqual(triggers.notice("what time is it", "It's 14:25.",
                                         skill="current_time", route="trigger"), [])

    def test_the_contraction_counts(self):
        """Matching only "I am not able" missed "I'm not able", which is the form it actually uses."""
        self.assertTrue(triggers.said_it_couldnt("I'm not able to send money."))
        self.assertTrue(triggers.said_it_couldnt("I am unable to do that."))
        self.assertFalse(triggers.said_it_couldnt("I can do that right away."))

    def test_corrections_in_the_words_people_use(self):
        for said in ("no, I meant celsius", "that's wrong", "that is wrong", "nope", "try again",
                     "that didn't work"):
            self.assertTrue(triggers.is_correction(said), said)
        for said in ("what time is it", "nothing is wrong with it", "notes on no-code"):
            self.assertFalse(triggers.is_correction(said), said)

    def test_crashing_skills_become_repair_proposals_with_the_inputs(self):
        for i in range(5):
            telemetry.record("weather", request=f"weather in {i}", crashed=True, answer="KeyError")
        raised = triggers.from_crashes()
        self.assertEqual(raised[0]["kind"], "repair")
        self.assertTrue(raised[0]["evidence"])

    def test_a_skill_with_one_bad_run_is_not_condemned(self):
        telemetry.record("weather", request="x", crashed=True)
        telemetry.record("weather", request="y", answer="fine")
        self.assertEqual(triggers.from_crashes(), [])

    def test_the_live_watcher_is_wired_into_a_turn(self):
        from core.config import load_settings
        from core.orchestrator import Jarvis
        from tests.helpers import FakeLLM

        jarvis = Jarvis(load_settings(), llm=FakeLLM())
        jarvis._finish("transcribe this audio", ("I couldn't build that.", None, "evolution-failed"), 0.0)
        self.assertEqual(proposals.pending()[0]["kind"], "skill")


class Fake(maintenance.Hands):
    """What JARVIS can do, replaced with a notebook."""

    def __init__(self, gaps=(), health=None):
        self.did = []
        self._gaps = list(gaps)
        self._health = health or {}

    def health(self, skill):
        return self._health.get(skill, telemetry.health(skill))

    def source(self, skill):
        return "the old source"

    def repair(self, skill, why, known_cases):
        self.did.append(("repair", skill, len(known_cases)))
        return True, "repaired"

    def build(self, request):
        self.did.append(("build", request))
        return True, "built_skill", ""

    def retire(self, skill):
        self.did.append(("retire", skill))
        return True

    def roll_back(self, entry):
        self.did.append(("roll_back", entry["skill"]))
        return True

    def gaps(self):
        return self._gaps


class MaintenanceTests(IsolatedCase):
    def gap(self):
        return [{"asked": "transcribe audio", "times": 2, "phrasings": ["transcribe audio"]}]

    def test_in_propose_mode_it_notices_and_does_nothing(self):
        # This used to pass without setting the mode at all, on `earned` with no survivals - so it was
        # really testing the deadlock that the provisional licence removed, under the name of propose
        # mode. Saying which mode it means is the point of the test.
        trust.set_mode("propose")
        hands = Fake(gaps=self.gap())
        self.assertEqual(maintenance.run(hands), [])
        self.assertEqual(hands.did, [])
        self.assertTrue(proposals.pending(), "it should still have written the proposal down")

    def test_cold_in_earned_mode_it_tries_exactly_one(self):
        """The provisional licence, from the outside: one change, then it waits to be judged."""
        hands = Fake(gaps=self.gap())
        said = maintenance.run(hands)
        self.assertEqual([what for what, _ in hands.did], ["build"])
        self.assertEqual(len(probation.watching()), 1)

        # Second pass, nothing settled: it must not reach for another one of the same kind.
        hands.did.clear()
        maintenance.run(hands, now=clock.now() + maintenance.PASS_HOURS * 3600 + 1)
        self.assertEqual([what for what, _ in hands.did if what == "build"], [])

    def test_in_auto_mode_it_acts(self):
        trust.set_mode("auto")
        hands = Fake(gaps=self.gap())
        said = maintenance.run(hands)
        self.assertEqual(hands.did[0][0], "build")
        self.assertIn("Built", said[0])

    def test_what_it_changes_goes_on_probation(self):
        trust.set_mode("auto")
        maintenance.run(Fake(gaps=self.gap()))
        self.assertEqual([r["skill"] for r in probation.watching()], ["built_skill"])

    def test_it_will_not_do_more_than_its_budget_in_one_pass(self):
        """A system that can repair itself can repair itself into a hole in an afternoon."""
        trust.set_mode("auto")
        many = [{"asked": f"do thing number {i}", "times": 2, "phrasings": []} for i in range(6)]
        hands = Fake(gaps=many)
        maintenance.run(hands, budget=2)
        self.assertEqual(len(hands.did), 2)

    def test_it_never_acts_on_something_inferred_from_its_own_wording(self):
        trust.set_mode("auto")
        proposals.propose("skill", "send money", "it said it couldn't", needs_person=True)
        hands = Fake()
        maintenance.run(hands)
        self.assertEqual(hands.did, [])
        self.assertEqual(proposals.pending()[0]["state"], "pending")

    def test_a_stop_stops_everything(self):
        trust.set_mode("auto")
        trust.stop("enough")
        hands = Fake(gaps=self.gap())
        self.assertIn("stopped", maintenance.run(hands)[0].lower())
        self.assertEqual(hands.did, [])

    def test_probation_is_swept_before_anything_new_is_built_on_top(self):
        trust.set_mode("auto")
        probation.start("repair", "weather", before={"runs": 10, "trouble": 0.1},
                        now=time.time() - 60)
        hands = Fake(health={"weather": {"runs": 30, "trouble": 0.9}})
        said = maintenance.run(hands)
        self.assertEqual(hands.did[0][0], "roll_back")
        self.assertIn("Rolled back", said[0])

    def test_a_repair_is_given_everything_already_learned(self):
        """So a repair cannot quietly undo a fix made last month."""
        trust.set_mode("auto")
        cases.learn("make the weather work", [{"ask": "weather in pune", "expect": {}}])
        proposals.propose("repair", "weather", "crashes", request="make the weather work")
        hands = Fake()
        maintenance.run(hands)
        self.assertEqual(hands.did[0][0], "repair")
        self.assertGreater(hands.did[0][2], 0, "the known cases should have been handed over")

    def test_a_pass_is_not_due_again_straight_away(self):
        maintenance.run(Fake())
        self.assertFalse(maintenance.due())
        self.assertTrue(maintenance.due(time.time() + maintenance.PASS_HOURS * 3600 + 60))

    def test_a_failed_change_is_recorded_as_failed_not_applied(self):
        trust.set_mode("auto")

        class Broken(Fake):
            def build(self, request):
                return False, "", "the forge refused"

        proposals.propose("skill", "some thing", "asked twice", request="some thing")
        maintenance.run(Broken())
        self.assertEqual(proposals.get(proposals._load()[0]["id"])["state"], "failed")


class IsolationTests(IsolatedCase):
    """A test run must not be able to write into the history the evolution loop reads back.

    It could. The conversation store lives inside the repository rather than the user data directory,
    so JARVIS_DATA_DIR - which exists precisely so a test cannot touch real data - did not cover it. A
    day of test scripts put twelve invented requests into the real history, and the loop then did
    exactly its job and proposed building a skill for a request nobody had ever made.
    """

    def test_the_history_follows_the_isolation_flag(self):
        from core.config import memory_dir

        self.assertTrue(str(memory_dir()).startswith(str(self.tmp)),
                        f"{memory_dir()} is not inside the test's own directory")

    def test_without_the_flag_it_is_the_real_one(self):
        import os

        from core.config import MEMORY_DIR, memory_dir

        with mock.patch.dict(os.environ, {k: v for k, v in os.environ.items()
                                          if k != "JARVIS_DATA_DIR"}, clear=True):
            self.assertEqual(memory_dir(), MEMORY_DIR)

    def test_what_a_test_writes_cannot_become_a_proposal_about_real_use(self):
        from core.config import MEMORY_DIR, load_settings
        from core.orchestrator import Jarvis
        from tests.helpers import FakeLLM

        jarvis = Jarvis(load_settings(), llm=FakeLLM())
        for _ in range(3):
            jarvis.memory.record("some invented request", "nope", None, "evolution-failed", "fake")
        self.assertTrue(str(jarvis.memory.directory).startswith(str(self.tmp)))
        # Read the REAL store by its own path, not through memory_dir(), which under a test correctly
        # points back at the test's own directory - the first version of this assertion checked the
        # file it had just written and passed for the wrong reason.
        real = (MEMORY_DIR / "interactions.jsonl")
        if real.exists():
            self.assertNotIn("some invented request", real.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
