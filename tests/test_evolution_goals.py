"""Goals, the self-improving forge prompt, and weeks of simulated operation."""
import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tests.helpers import IsolatedCase  # noqa: E402

from core.evolution import genome, goals, maintenance, proposals, soak, trust  # noqa: E402


class Hands(maintenance.Hands):
    def __init__(self):
        self.did = []

    def retire(self, skill):
        self.did.append(("retire", skill))
        return True

    def build(self, request):
        self.did.append(("build", request))
        return True, "rebuilt", ""


class GoalTests(IsolatedCase):
    def keeps_failing(self, target="weather_fetch", times=4):
        for i in range(times):
            item = proposals.propose("repair", target, f"crashed again ({i})")
            proposals.mark(item["id"], "failed", "no good")

    def test_one_failure_is_an_incident_not_a_goal(self):
        item = proposals.propose("repair", "weather_fetch", "crashed once")
        proposals.mark(item["id"], "failed", "no good")
        self.assertEqual(goals.refresh(), [])

    def test_something_that_keeps_coming_back_becomes_one(self):
        self.keeps_failing()
        self.assertEqual([g["title"] for g in goals.refresh()], ["weather_fetch"])

    def test_refreshing_twice_does_not_make_two_goals(self):
        self.keeps_failing()
        goals.refresh()
        goals.refresh()
        self.assertEqual(len(goals._load()), 1)

    def test_the_ladder_is_repair_then_rebuild_then_patch_then_ask(self):
        """Four rungs, cheapest first, and the one that can reach JARVIS's own code third.

        The order is the whole safety argument for that rung existing: by the time it is reached, the two
        answers that only touch a skill have both been tried on this exact weakness and both failed.
        """
        self.keeps_failing()
        goals.refresh()
        hands = Hands()
        steps = []
        for _ in range(4):
            steps.append(goals.pursue(hands, budget=1)[0])
        self.assertIn("queued a repair", steps[0])
        self.assertIn("Rebuilt", steps[1])
        self.assertIn("my own source", steps[2])
        self.assertIn("run out of ideas", steps[3])

    def test_a_rebuild_retires_the_old_one_first(self):
        """So the forge cannot be anchored by a design that was wrong from the first draft."""
        self.keeps_failing()
        goals.refresh()
        hands = Hands()
        goals.pursue(hands)
        goals.pursue(hands)
        self.assertEqual([what for what, _ in hands.did], ["retire", "build"])

    def test_the_ladder_has_a_top(self):
        """A loop that never gives up spends your afternoon rewriting the same broken file."""
        self.keeps_failing()
        goals.refresh()
        hands = Hands()
        for _ in range(6):
            goals.pursue(hands)
        self.assertEqual([g["state"] for g in goals._load()], ["asking"])
        self.assertTrue(any(p["needs_person"] for p in proposals.pending()))

    def test_asking_means_asking_not_doing(self):
        self.keeps_failing()
        goals.refresh()
        hands = Hands()
        for _ in range(3):
            goals.pursue(hands)
        before = list(hands.did)
        goals.pursue(hands)
        self.assertEqual(hands.did, before, "a goal that has given up must not keep acting")

    def test_related_weaknesses_become_one_goal(self):
        self.keeps_failing("the weather skill keeps crashing", 4)
        self.keeps_failing("weather skill crashing again", 4)
        self.assertEqual(len(goals.refresh()), 1)


class GenomeTests(IsolatedCase):
    def rule(self, text="Never import urllib; use the action broker instead."):
        return genome.suggest(text)

    def scores(self, *pairs):
        """A benchmark that returns the given (with, without) scores in order."""
        flat = [s for pair in pairs for s in pair]
        it = iter(flat)
        return lambda: {"score": next(it), "learned_score": None, "rows": [], "ts": 0}

    def test_a_rule_that_helps_every_round_is_adopted(self):
        keep, _why = genome.consider(self.rule(), self.scores((0.9, 0.7), (0.95, 0.8)))
        self.assertTrue(keep)
        self.assertEqual(len(genome.adopted()), 1)

    def test_a_rule_that_hurts_once_is_dropped(self):
        """An average hides a rule that helps twice and ruins the third."""
        keep, why = genome.consider(self.rule(), self.scores((0.9, 0.7), (0.6, 0.9)))
        self.assertFalse(keep)
        self.assertIn("worse", why)

    def test_a_rule_that_changes_nothing_is_dropped(self):
        keep, why = genome.consider(self.rule(), self.scores((0.9, 0.9), (0.9, 0.9)))
        self.assertFalse(keep)
        self.assertIn("not worse is not a reason", why)

    def test_losing_on_real_requests_sinks_a_rule_that_wins_on_the_fixed_tasks(self):
        """The exact failure this exists to stop: gaming three puzzles while making your work worse."""
        it = iter([{"score": 0.95, "learned_score": 0.3}, {"score": 0.90, "learned_score": 0.9}])
        keep, _why = genome.consider(self.rule(), lambda: next(it), rounds=1)
        self.assertFalse(keep)

    def test_only_adopted_rules_reach_the_forge(self):
        self.rule()
        self.assertEqual(genome.guidelines(), [])
        genome.consider(genome.candidates()[0], self.scores((0.9, 0.7), (0.95, 0.8)))
        self.assertEqual(len(genome.guidelines()), 1)

    def test_a_trial_that_blows_up_does_not_leave_the_rule_switched_on(self):
        """A rule left silently active would poison every later draft."""
        def explode():
            raise RuntimeError("the benchmark fell over")

        keep, why = genome.consider(self.rule(), explode)
        self.assertFalse(keep)
        self.assertIn("went wrong", why)
        self.assertEqual(genome._trialling, "")
        self.assertEqual(genome.guidelines(), [])

    def test_the_same_rule_is_not_suggested_twice(self):
        self.rule()
        self.assertIsNone(self.rule())

    def test_a_rule_too_short_to_mean_anything_is_refused(self):
        self.assertIsNone(genome.suggest("be better"))

    def test_only_repeated_mistakes_become_candidates(self):
        """A mistake made once is an accident; the same one in four drafts is a gap in the prompt."""
        genome.from_lessons(["a mistake that happened only the one time"])
        self.assertEqual(genome.candidates(), [])
        genome.from_lessons(["the very same mistake again and again"] * 3)
        self.assertEqual(len(genome.candidates()), 1)

    def test_the_forge_is_actually_given_them(self):
        from evolution_engine import drafter

        genome.consider(self.rule(), self.scores((0.9, 0.7), (0.95, 0.8)))
        self.assertIn("urllib", " ".join(drafter._house_rules()))


class SoakTests(unittest.TestCase):
    """The simulation itself - run short here, long by hand."""

    def test_a_few_days_hold_every_invariant(self):
        report = soak.run(days=4, seed=11, mode="auto")
        self.assertEqual(report["broken"], [])
        self.assertTrue(report["ok"])
        self.assertGreater(report["passes"], 0)

    def test_it_actually_exercises_the_loop_rather_than_idling(self):
        """A soak where nothing happens proves nothing. This is the check that the check works."""
        report = soak.run(days=10, seed=3, mode="auto")
        self.assertGreater(report["applied"], 0, "nothing was ever applied")

    def test_a_stopped_loop_is_still_a_valid_world(self):
        report = soak.run(days=3, seed=5, mode="propose")
        self.assertEqual(report["broken"], [])

    def test_it_leaves_the_real_clock_and_data_directory_alone(self):
        from core.evolution import clock

        before = os.environ.get("JARVIS_DATA_DIR")
        soak.run(days=2, seed=1)
        self.assertEqual(os.environ.get("JARVIS_DATA_DIR"), before)
        self.assertGreater(clock.now(), 1_700_000_000)

    def test_every_invariant_is_named(self):
        """Thirteen: the original eight, two for the lifted ceilings, and three for the newer freedoms.

        A count is pinned here on purpose. Adding a thing the loop may do and forgetting to add the rule
        that bounds it is the failure this test exists to make noisy.
        """
        self.assertEqual(len(soak.INVARIANTS), 13)
        self.assertTrue(all(isinstance(name, str) and name for name in soak.INVARIANTS))
        for expected in ("no patch while patches are off", "nothing invented while inventing is off",
                         "a thin reading is never believed", "an unproven kind tries one at a time",
                         "the charter stays small"):
            self.assertIn(expected, soak.INVARIANTS)

    @unittest.skipUnless(os.environ.get("JARVIS_SLOW_TESTS"), "set JARVIS_SLOW_TESTS=1 for the long soak")
    def test_six_weeks_across_several_seeds(self):
        for seed in range(1, 5):
            report = soak.run(days=45, seed=seed, mode="auto")
            self.assertEqual(report["broken"], [], f"seed {seed}")


if __name__ == "__main__":
    unittest.main()
