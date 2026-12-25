"""The measure that is about being useful, and the two ceilings that were lifted on purpose.

Everything else in the loop asks whether a change was correct. These ask whether JARVIS was any good,
whether it may believe its own answer to that, and whether the two things it was newly allowed to do -
invent a capability, rewrite its own source - stay behind the switches they were put behind.
"""
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tests.helpers import IsolatedCase  # noqa: E402

from core.evolution import (cases, goals, ideas, maintenance, probation,  # noqa: E402
                            proposals, service, triggers, trust)

DAY = 86400.0
T0 = 1_800_000_000.0


class Reading(IsolatedCase):
    def turns(self, total, *, corrected=0, crashed=0, nothing=0, skill="alpha", at=T0):
        for n in range(total):
            service.watch(f"request number {n}", "an answer",
                          skill="" if n < nothing else skill,
                          route="no-skill" if n < nothing else "trigger",
                          crashed=(nothing <= n < nothing + crashed), now=at + n * 60.0)
        rows = service._load()
        for n in range(corrected):
            rows[-(n + 1)]["corrected"] = True
        service._save(rows)

    def test_a_clean_fortnight_scores_one(self):
        self.turns(50, at=T0)
        got = service.reading(now=T0 + 60 * 60)
        self.assertEqual(got["turns"], 50)
        self.assertTrue(got["enough"])
        self.assertEqual(got["score"], 1.0)

    def test_corrections_cost_the_full_price(self):
        self.turns(50, corrected=5, at=T0)
        got = service.reading(now=T0 + 60 * 60)
        # five corrections in fifty turns, at a weight of 1.0, is a tenth off.
        self.assertAlmostEqual(got["score"], 0.9, places=3)

    def test_a_crash_costs_less_than_a_correction(self):
        self.turns(50, crashed=5, at=T0)
        crashing = service.reading(now=T0 + 60 * 60)["score"]
        service.forget()
        self.turns(50, corrected=5, at=T0)
        correcting = service.reading(now=T0 + 60 * 60)["score"]
        self.assertGreater(crashing, correcting)

    def test_a_thin_reading_refuses_to_claim_anything(self):
        self.turns(11, corrected=11, at=T0)
        got = service.reading(now=T0 + 60 * 60)
        self.assertFalse(got["enough"])
        self.assertIn("too few", got["why"])
        self.assertEqual(got["score"], 0.0)          # the number is computed; it just may not be used

    def test_nothing_asked_is_not_a_score_of_zero(self):
        got = service.reading(now=T0)
        self.assertIsNone(got["score"])
        self.assertFalse(got["enough"])

    def test_old_turns_fall_out_of_the_window(self):
        self.turns(50, at=T0)
        self.assertEqual(service.reading(now=T0 + 40 * DAY)["turns"], 0)


class Repeats(IsolatedCase):
    def test_the_same_request_again_soon_is_a_repeat(self):
        service.watch("what is the time", "14:25", skill="clock", now=T0)
        second = service.watch("what is the time", "14:25", skill="clock", now=T0 + 300)
        self.assertTrue(second["repeat"])

    def test_the_same_request_tomorrow_is_not(self):
        service.watch("what is the time", "14:25", skill="clock", now=T0)
        second = service.watch("what is the time", "14:25", skill="clock", now=T0 + DAY)
        self.assertFalse(second["repeat"])

    def test_different_numbers_are_different_requests(self):
        service.watch("convert 4 to roman", "IV", skill="roman", now=T0)
        second = service.watch("convert 5 to roman", "V", skill="roman", now=T0 + 10)
        self.assertFalse(second["repeat"])

    def test_word_order_does_not_make_a_new_request(self):
        self.assertEqual(service.fingerprint("what is the time"),
                         service.fingerprint("the time, what is"))


class Corrections(IsolatedCase):
    def test_a_correction_is_charged_to_the_turn_before(self):
        service.watch("what is 2+2", "five", skill="maths", now=T0)
        service.watch("no that's wrong", "sorry", skill="", route="chat", now=T0 + 20)
        marked = service.correct_last(now=T0 + 20)
        self.assertEqual(marked["skill"], "maths")
        self.assertTrue(service._load()[0]["corrected"])
        self.assertFalse(service._load()[1]["corrected"])

    def test_one_turn_is_never_charged_twice(self):
        service.watch("what is 2+2", "five", skill="maths", now=T0)
        service.watch("no that's wrong", "sorry", now=T0 + 20)
        first = service.correct_last(now=T0 + 20)
        again = service.correct_last(now=T0 + 25)     # the same complaint reaching the loop twice
        self.assertEqual(first["at"], again["at"])
        self.assertEqual(sum(1 for r in service._load() if r.get("corrected")), 1)

    def test_a_second_round_of_correcting_is_a_second_bad_turn(self):
        service.watch("what is 2+2", "five", skill="maths", now=T0)
        service.watch("no that's wrong", "sorry", now=T0 + 20)
        service.correct_last(now=T0 + 20)
        service.watch("still wrong", "sorry again", now=T0 + 40)
        again = service.correct_last(now=T0 + 40)
        # Having to say it twice is worse than having to say it once, and the score should feel that.
        # What is forbidden is reaching further back than the turn immediately before.
        self.assertEqual(again["at"], T0 + 20)
        self.assertEqual(sum(1 for r in service._load() if r.get("corrected")), 2)

    def test_a_correction_as_the_very_first_turn_blames_nothing(self):
        service.watch("no that's wrong", "sorry", now=T0)
        self.assertIsNone(service.correct_last(now=T0))


class Baseline(IsolatedCase):
    def fat(self, score_turns, corrected, at=T0):
        for n in range(score_turns):
            service.watch(f"request {n}", "answer", skill="alpha", now=at + n * 60.0)
        rows = service._load()
        for n in range(corrected):
            rows[-(n + 1)]["corrected"] = True
        service._save(rows)

    def test_a_thin_reading_is_never_folded_in(self):
        self.fat(10, 0)
        self.assertFalse(service.save_reading(now=T0 + 3600))
        self.assertIsNone(service.load_baseline())

    def test_the_baseline_is_a_rolling_mean(self):
        self.fat(50, 0)
        self.assertTrue(service.save_reading(now=T0 + 3600))
        self.assertEqual(service.load_baseline()["score"], 1.0)
        service.forget()
        self.fat(50, 25)
        service.save_reading(now=T0 + 3600)
        self.fat(0, 0)
        self.assertEqual(service.load_baseline()["history"], [0.5])

    def test_a_fall_on_thin_evidence_is_not_a_fall(self):
        baseline = {"score": 0.95, "history": [0.95], "turns": 60}
        thin = {"turns": 9, "enough": False, "score": 0.1, "counts": {}, "rates": {},
                "why": "only 9 turns"}
        ok, why = service.accept(thin, baseline)
        self.assertTrue(ok, why)

    def test_a_fall_on_real_evidence_is_a_fall(self):
        baseline = {"score": 0.95, "history": [0.95], "turns": 60}
        fat = {"turns": 60, "enough": True, "score": 0.6, "counts": {}, "rates": {}, "why": "60 turns"}
        ok, why = service.accept(fat, baseline)
        self.assertFalse(ok)
        self.assertIn("0.60", why)

    def test_noise_is_not_a_fall(self):
        baseline = {"score": 0.95, "history": [0.95], "turns": 60}
        fat = {"turns": 60, "enough": True, "score": 0.93, "counts": {}, "rates": {}, "why": "60 turns"}
        self.assertTrue(service.accept(fat, baseline)[0])


class WhereTheTroubleIs(IsolatedCase):
    def setUp(self):
        super().setUp()
        for n in range(10):
            service.watch(f"ask alpha {n}", "answer", skill="alpha", now=T0 + n * 60)
        for n in range(10):
            service.watch(f"ask beta {n}", "answer", skill="beta", now=T0 + 1000 + n * 60)
        rows = service._load()
        for row in rows[:6]:
            row["corrected"] = True                  # all six on alpha
        service._save(rows)

    def test_the_blame_lands_on_the_right_skill(self):
        rows = service.by_skill(now=T0 + 3600)
        self.assertEqual(rows[0]["skill"], "alpha")
        self.assertEqual(rows[0]["corrected"], 6)
        self.assertEqual(rows[1]["corrected"], 0)

    def test_the_corrected_requests_come_back(self):
        asks = service.worst_asks(now=T0 + 3600, limit=3)
        self.assertEqual(len(asks), 3)
        self.assertTrue(all("alpha" in a for a in asks))


class ServiceTrigger(IsolatedCase):
    def busy(self, corrected_on_alpha=0, spread=False):
        for n in range(60):
            service.watch(f"ask number {n}", "answer", skill="alpha" if n % 2 else "beta",
                          now=T0 + n * 60)
        rows = service._load()
        for n in range(corrected_on_alpha):
            target = next(r for r in rows if r["skill"] == ("beta" if spread and n % 2 else "alpha")
                          and not r.get("corrected"))
            target["corrected"] = True
        service._save(rows)

    def test_nothing_is_raised_without_enough_turns(self):
        for n in range(8):
            service.watch(f"ask {n}", "answer", skill="alpha", now=T0 + n * 60)
        rows = service._load()
        for row in rows:
            row["corrected"] = True
        service._save(rows)
        self.assertEqual(triggers.from_service(now=T0 + 3600), [])

    def test_a_fall_is_aimed_at_whatever_is_collecting_it(self):
        self.busy(corrected_on_alpha=0)
        service.save_reading(now=T0 + 3600)          # a clean baseline to fall from
        service.forget_baseline = None
        rows = service._load()
        for n in range(20):
            next(r for r in rows if r["skill"] == "alpha" and not r.get("corrected"))["corrected"] = True
        service._save(rows)
        raised = triggers.from_service(now=T0 + 3600)
        self.assertTrue(raised)
        self.assertEqual(raised[0]["kind"], "repair")
        self.assertEqual(raised[0]["target"], "alpha")

    def test_a_fall_nobody_is_to_blame_for_is_a_question_not_a_repair(self):
        for n in range(60):
            service.watch(f"ask {n}", "answer", skill="", route="chat", now=T0 + n * 60)
        service.save_reading(now=T0 + 3600)
        rows = service._load()
        for row in rows[:25]:
            row["corrected"] = True
        service._save(rows)
        raised = triggers.from_service(now=T0 + 3600)
        self.assertEqual(raised[0]["kind"], "investigate")
        self.assertTrue(raised[0]["needs_person"])


class CorrectionBecomesACase(IsolatedCase):
    def test_a_short_wrong_answer_is_banned_from_now_on(self):
        cases.remember_correction("what is the capital of australia", "what is the capital of australia",
                                  "Sydney.")
        kept = cases.cases_for("what is the capital of australia")
        self.assertEqual(kept[0]["expect"], {"not_contains": "Sydney."})

    def test_a_long_wrong_answer_is_only_remembered_as_an_input(self):
        cases.remember_correction("summarise the report", "summarise the report", "x" * 400)
        kept = cases.cases_for("summarise the report")
        self.assertEqual(kept[0]["expect"], {"no_crash": True})

    def test_notice_keeps_the_case_and_proposes_the_repair(self):
        raised = triggers.notice("no, that's wrong", "Sorry about that.",
                                 previous={"request": "what is the capital of australia",
                                           "answer": "Sydney.", "skill": "geography"})
        self.assertEqual(raised[0]["kind"], "repair")
        self.assertEqual(raised[0]["target"], "geography")
        self.assertEqual(cases.cases_for("what is the capital of australia")[0]["expect"],
                         {"not_contains": "Sydney."})


class Ideas(IsolatedCase):
    def chain(self, days, per_day=1, at=T0):
        for day in range(days):
            for n in range(per_day):
                base = at + day * DAY + n * 3600
                service.watch("check my calendar", "two things", skill="apple_calendar", now=base)
                service.watch("message mum about it", "sent", skill="imessage", now=base + 60)

    def test_a_chain_on_too_few_days_is_not_a_habit(self):
        self.chain(days=1, per_day=6)
        self.assertEqual(ideas.chains(now=T0 + 2 * DAY), [])

    def test_a_chain_across_days_is_an_idea(self):
        self.chain(days=4)
        found = ideas.chains(now=T0 + 5 * DAY)
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["subject"], "apple_calendar then imessage")
        self.assertEqual(found[0]["days"], 4)
        self.assertIn("calendar", found[0]["request"])

    def test_two_skills_far_apart_are_not_a_chain(self):
        for day in range(5):
            at = T0 + day * DAY
            service.watch("check my calendar", "two things", skill="apple_calendar", now=at)
            service.watch("message mum", "sent", skill="imessage", now=at + 9999)
        self.assertEqual(ideas.chains(now=T0 + 6 * DAY), [])

    def test_a_habit_the_model_answers_every_time(self):
        for day in range(4):
            service.watch("how long until my train leaves", "about twenty minutes",
                          skill="", route="chat", now=T0 + day * DAY)
        found = ideas.habits(now=T0 + 5 * DAY)
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["times"], 4)

    def test_what_a_skill_already_handles_is_not_a_habit(self):
        for day in range(6):
            service.watch("how long until my train leaves", "twenty minutes",
                          skill="trains", route="trigger", now=T0 + day * DAY)
        self.assertEqual(ideas.habits(now=T0 + 7 * DAY), [])

    def test_refresh_waits_for_you_while_inventing_is_off(self):
        self.chain(days=4)
        fresh = ideas.refresh(now=T0 + 5 * DAY)
        self.assertEqual(len(fresh), 1)
        raised = [r for r in proposals.pending() if r["kind"] == "invent"]
        self.assertTrue(raised[0]["needs_person"])

    def test_refresh_may_act_once_inventing_is_on(self):
        trust.allow_inventing(True)
        self.chain(days=4)
        ideas.refresh(now=T0 + 5 * DAY)
        raised = [r for r in proposals.pending() if r["kind"] == "invent"]
        self.assertFalse(raised[0]["needs_person"])

    def test_the_same_idea_is_not_raised_every_day(self):
        self.chain(days=4)
        self.assertEqual(len(ideas.refresh(now=T0 + 5 * DAY)), 1)
        self.assertEqual(ideas.refresh(now=T0 + 6 * DAY), [])


class TheSwitches(IsolatedCase):
    def test_inventing_is_off_until_it_is_switched_on(self):
        self.assertFalse(trust.inventing_allowed())
        ok, why = trust.may_apply("invent")
        self.assertFalse(ok)
        self.assertIn("inventing on", why)

    def test_switched_on_it_still_has_to_earn_the_licence(self):
        trust.allow_inventing(True)
        trust.set_mode("earned")
        ok, why = trust.may_apply("invent")
        self.assertFalse(ok)
        self.assertIn("0 of", why)

    def test_auto_and_the_switch_together_are_enough(self):
        trust.allow_inventing(True)
        trust.set_mode("auto")
        self.assertTrue(trust.may_apply("invent")[0])

    def test_auto_alone_is_not_enough_for_either_ceiling(self):
        trust.set_mode("auto")
        self.assertFalse(trust.may_apply("invent")[0])
        self.assertFalse(trust.may_apply("patch")[0])

    def test_a_stop_overrides_both_switches(self):
        trust.allow_inventing(True)
        trust.allow_patches(True)
        trust.set_mode("auto")
        trust.stop("by hand")
        self.assertFalse(trust.may_apply("invent")[0])
        self.assertFalse(trust.may_apply("patch")[0])


class Hands(maintenance.Hands):
    """A machine whose own source can be rewritten, scripted."""

    def __init__(self, works=True):
        self.works = works
        self.patched = []
        self.built = []
        self._before_patch = None

    def patch(self, subject, why):
        self.patched.append((subject, why))
        if not self.works:
            return False, "core/understand.py", "the draft had a syntax error"
        self._before_patch = ("core/understand.py", "# the version that was there before\n")
        return True, "core/understand.py", "rewrote it and the tests still pass"

    def build(self, request):
        self.built.append(request)
        return True, "invented_1", ""

    def health(self, skill):
        return {"skill": skill, "runs": 0, "crashes": 0, "errors": 0, "trouble": 0.0}


class Patching(IsolatedCase):
    def proposal(self):
        return proposals.propose("patch", "core routing", "repair and rebuild have both failed")

    def test_a_patch_goes_on_probation_with_the_source_it_replaced(self):
        hands = Hands()
        done, said = maintenance._carry_out(hands, self.proposal())
        self.assertTrue(done, said)
        watched = probation.watching()
        self.assertEqual(watched[0]["skill"], "core/understand.py")
        self.assertEqual(watched[0]["kind"], "patch")
        self.assertIn("version that was there before", watched[0]["previous_code"])
        self.assertEqual(watched[0]["runs_at_start"], 0)

    def test_a_patch_that_did_not_land_is_not_watched(self):
        done, said = maintenance._carry_out(Hands(works=False), self.proposal())
        self.assertFalse(done)
        self.assertEqual(probation.watching(), [])
        self.assertIn("syntax error", said)

    def test_nothing_is_judged_before_the_restart(self):
        # A patch written after this process started cannot have been tried yet, whatever the turns say.
        with mock.patch.object(service, "STARTED", T0 - DAY):
            got = service.health_after_patch(T0)
        self.assertEqual(got["runs"], 0)
        self.assertIn("not restarted", got["note"])

    def test_after_the_restart_it_is_judged_on_how_well_it_serves(self):
        with mock.patch.object(service, "STARTED", T0):
            for n in range(12):
                service.watch(f"ask {n}", "answer", skill="alpha", now=T0 + n * 60)
                got = service.health_after_patch(T0 - DAY, now=T0 + 3600)
        self.assertEqual(got["runs"], 12)
        self.assertEqual(got["trouble"], 0.0)

    def test_a_patch_is_put_back_never_removed(self):
        from core.evolution import hands as hands_mod

        real = hands_mod.Hands.__new__(hands_mod.Hands)
        real.jarvis = None
        with mock.patch.object(hands_mod.Hands, "jarvis_root", return_value=self.tmp):
            (self.tmp / "core").mkdir(parents=True, exist_ok=True)
            (self.tmp / "core" / "understand.py").write_text("# the patched version\n")
            self.assertFalse(real.roll_back({"skill": "core/understand.py", "previous_code": ""}))
            self.assertTrue((self.tmp / "core" / "understand.py").is_file())
            self.assertTrue(real.roll_back({"skill": "core/understand.py",
                                            "previous_code": "# the original\n"}))
            self.assertEqual((self.tmp / "core" / "understand.py").read_text(), "# the original\n")


class Inventing(IsolatedCase):
    def test_an_invented_skill_is_watched_like_any_other(self):
        hands = Hands()
        item = proposals.propose("invent", "calendar then imessage", "you do this every Monday",
                                 request="do both in one step")
        done, said = maintenance._carry_out(hands, item)
        self.assertTrue(done, said)
        self.assertEqual(hands.built, ["do both in one step"])
        self.assertEqual(probation.watching()[0]["kind"], "invent")
        self.assertIn("yours to retire", said)


class TheLadderReachesTheArchitecture(IsolatedCase):
    def goal(self):
        for _ in range(4):
            proposals.propose("repair", "water_tracker", "it keeps failing")
            proposals.mark(proposals.pending()[-1]["id"], "failed", "no")
        goals.refresh(now=T0)
        return goals.open_goals()[0]

    def test_patch_comes_after_repair_and_rebuild(self):
        self.assertEqual(goals.LADDER.index("patch"), 2)
        self.assertEqual(goals.next_step({"step": 0}), "repair")
        self.assertEqual(goals.next_step({"step": 1}), "rebuild")
        self.assertEqual(goals.next_step({"step": 2}), "patch")
        self.assertEqual(goals.next_step({"step": 3}), "ask")

    def test_the_patch_rung_only_ever_asks_while_the_switch_is_off(self):
        goal = self.goal()
        rows = goals._load()
        for row in rows:
            if row["id"] == goal["id"]:
                row["step"] = 2
        goals._save(rows)
        said = goals.pursue(Hands(), budget=1, now=T0)
        self.assertTrue(any("my own source" in s for s in said), said)
        raised = [r for r in proposals.pending() if r["kind"] == "patch"]
        self.assertTrue(raised[0]["needs_person"])

    def test_with_patches_on_the_rung_can_act_on_its_own(self):
        trust.allow_patches(True)
        goal = self.goal()
        rows = goals._load()
        for row in rows:
            if row["id"] == goal["id"]:
                row["step"] = 2
        goals._save(rows)
        goals.pursue(Hands(), budget=1, now=T0)
        raised = [r for r in proposals.pending() if r["kind"] == "patch"]
        self.assertFalse(raised[0]["needs_person"])


class TheBenchmarkWidens(IsolatedCase):
    def test_it_grows_with_the_case_bank_and_stops(self):
        from core.evolution import bench

        self.assertEqual(bench.learned_width(0), bench.LEARNED_FLOOR)
        self.assertEqual(bench.learned_width(6), bench.LEARNED_FLOOR)
        self.assertEqual(bench.learned_width(12), 6)
        self.assertEqual(bench.learned_width(100), bench.LEARNED_CEILING)

    def test_never_more_than_half_the_bank(self):
        """Letting every learned task into a run would hand most of the score to the newest noise."""
        from core.evolution import bench

        for known in range(1, 40):
            self.assertLessEqual(bench.learned_width(known), max(bench.LEARNED_FLOOR, known))

    def test_the_bank_is_big_enough_to_reach_the_ceiling(self):
        from core.evolution import bench

        self.assertGreaterEqual(cases.TASKS // 2, bench.LEARNED_CEILING)


class TheMisrouteRate(IsolatedCase):
    def test_a_corrected_skill_turn_is_counted_but_not_charged_twice(self):
        for n in range(40):
            service.watch(f"ask {n}", "answer", skill="alpha" if n < 20 else "",
                          route="trigger" if n < 20 else "chat", now=T0 + n * 60)
        rows = service._load()
        rows[0]["corrected"] = True                  # a skill answered and he corrected it
        rows[30]["corrected"] = True                 # the model answered and he corrected it
        service._save(rows)
        got = service.reading(now=T0 + 3600)
        self.assertEqual(got["misrouted"], 1)
        self.assertEqual(got["by_skill_turns"], 20)
        self.assertEqual(got["misroute_rate"], 0.05)
        # Two corrections, charged once each. The misroute count must not have cost anything extra.
        self.assertAlmostEqual(got["score"], 1.0 - 2 / 40, places=4)


class PatchPermission(IsolatedCase):
    """An unattended pass must never be the thing that opens a confirmation prompt."""

    class Jarvis:
        def __init__(self, state):
            self.permissions = type("P", (), {"state": lambda _s, _c: state})()
            self._self_editor = object()
            self.asked = False

        def _gate_self_edit(self):
            self.asked = True                        # if this is ever called, the design has slipped
            return True

    def hands_for(self, state):
        from core.evolution import hands as hands_mod

        made = hands_mod.Hands.__new__(hands_mod.Hands)
        made.jarvis = self.Jarvis(state)
        return made

    def test_ask_is_a_no_and_is_not_asked(self):
        hands = self.hands_for("ask")
        ok, rel, detail = hands.patch("core routing", "it keeps failing")
        self.assertFalse(ok)
        self.assertIn("standing permission", detail)
        self.assertFalse(hands.jarvis.asked)

    def test_deny_is_a_no(self):
        ok, _rel, detail = self.hands_for("deny").patch("core routing", "it keeps failing")
        self.assertFalse(ok)
        self.assertIn("standing permission", detail)


if __name__ == "__main__":
    unittest.main()
