"""What JARVIS was asked for and couldn't do - the half of self-reflection that adds rather than mends."""
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tests.helpers import IsolatedCase  # noqa: E402

from core import gaps  # noqa: E402

NOW = time.mktime(time.strptime("2026-09-30T12:00:00", "%Y-%m-%dT%H:%M:%S"))


def asked(text, route="evolution-failed", ago=3600.0):
    return {"ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(NOW - ago)),
            "request": text, "response": "", "route": route}


class ReadingTests(unittest.TestCase):
    def test_only_the_requests_that_delivered_nothing_count(self):
        rows = [asked("transcribe this audio"), asked("what is the capital of peru", route="chat"),
                asked("open chrome", route="trigger"), asked("make a gantt chart", route="no-skill")]
        self.assertEqual(len(gaps.misses(rows, NOW)), 2)

    def test_a_miss_from_last_year_no_longer_counts(self):
        rows = [asked("transcribe this audio", ago=400 * 86400)]
        self.assertEqual(gaps.misses(rows, NOW), [])

    def test_the_same_wish_in_different_words_is_one_gap(self):
        rows = [asked("transcribe this audio file"), asked("transcribe the audio for me"),
                asked("make me a gantt chart")]
        groups = gaps.cluster(gaps.misses(rows, NOW))
        self.assertEqual([len(g["asked"]) for g in groups], [2, 1])

    def test_the_gap_he_has_hit_most_comes_first(self):
        rows = [asked("make me a gantt chart", ago=10), asked("transcribe this audio", ago=400),
                asked("transcribe the audio", ago=300)]
        groups = gaps.cluster(gaps.misses(rows, NOW))
        self.assertIn("transcribe", groups[0]["asked"][0])

    def test_an_unreadable_timestamp_does_not_throw_the_lot_away(self):
        rows = [{"ts": "not a date", "request": "transcribe this", "route": "no-skill"}]
        self.assertEqual(len(gaps.misses(rows, NOW)), 1)


class ChoosingTests(IsolatedCase):
    def test_nothing_missed_means_nothing_to_try(self):
        self.assertIsNone(gaps.worth_trying([asked("hello", route="chat")], NOW))

    def test_it_offers_the_most_recent_phrasing_of_the_commonest_gap(self):
        rows = [asked("transcribe this audio file", ago=400), asked("transcribe the audio for me", ago=200)]
        gap = gaps.worth_trying(rows, NOW)
        self.assertEqual(gap["asked"], "transcribe the audio for me")
        self.assertEqual(gap["times"], 2)

    def test_a_gap_just_attempted_is_left_alone_for_the_day(self):
        rows = [asked("transcribe this audio"), asked("transcribe the audio")]
        gaps.note_attempt("transcribe this audio", "failed: no model", now=NOW - 3600)
        self.assertIsNone(gaps.worth_trying(rows, NOW))

    def test_a_gap_is_given_up_on_after_its_chances(self):
        rows = [asked("transcribe this audio"), asked("transcribe the audio")]
        for _ in range(gaps.ATTEMPTS):
            gaps.note_attempt("transcribe this audio", "failed", now=NOW - 10 * 86400)
        self.assertIsNone(gaps.worth_trying(rows, NOW))

    def test_giving_up_on_one_gap_does_not_hide_the_next(self):
        rows = [asked("transcribe this audio"), asked("transcribe the audio"), asked("make a gantt chart")]
        for _ in range(gaps.ATTEMPTS):
            gaps.note_attempt("transcribe this audio", "failed", now=NOW - 10 * 86400)
        gap = gaps.worth_trying(rows, NOW)
        self.assertIsNotNone(gap)
        self.assertIn("gantt", gap["asked"])

    def test_attempts_at_the_same_wish_are_counted_together_not_separately(self):
        gaps.note_attempt("transcribe this audio file", "failed", now=NOW - 10 * 86400)
        gaps.note_attempt("transcribe the audio for me", "failed", now=NOW - 9 * 86400)
        self.assertEqual(len(gaps.tried()), 1)
        self.assertEqual(gaps.tried()[0]["tries"], 2)


class StaleTests(unittest.TestCase):
    """A miss that would work today is not a gap - rebuilding it is how you end up with four calculators."""

    def test_a_request_that_routes_somewhere_now_is_no_longer_missing(self):
        rows = [asked("activate hand controls"), asked("make a gantt chart")]
        found = gaps.misses(rows, NOW, handled=lambda text: "hand" in text)
        self.assertEqual([m["asked"] for m in found], ["make a gantt chart"])

    def test_a_handled_check_that_throws_does_not_lose_the_gap(self):
        rows = [asked("make a gantt chart")]
        found = gaps.misses(rows, NOW, handled=lambda text: (_ for _ in ()).throw(RuntimeError("boom")))
        self.assertEqual(len(found), 1)


class BatchTests(IsolatedCase):
    """Ada-SI proposes 2-10 tools at once. Same idea, with the invention taken out."""

    def rows(self):
        return [asked("transcribe this audio", ago=500), asked("transcribe the audio", ago=400),
                asked("make a gantt chart", ago=300), asked("track my water intake", ago=200)]

    def test_several_come_back_commonest_first(self):
        found = gaps.several(self.rows(), now=NOW)
        self.assertEqual(found[0]["times"], 2)
        self.assertEqual(len(found), 3)

    def test_the_limit_is_respected(self):
        self.assertEqual(len(gaps.several(self.rows(), limit=2, now=NOW)), 2)

    def test_by_default_a_gap_that_has_had_its_turn_is_left_out(self):
        gaps.note_attempt("transcribe this audio", "failed", now=NOW - 3600)
        asked_for = [g["asked"] for g in gaps.several(self.rows(), now=NOW)]
        self.assertNotIn("transcribe the audio", asked_for)

    def test_but_it_can_be_shown_marked_as_spent(self):
        gaps.note_attempt("transcribe this audio", "failed", now=NOW - 3600)
        found = gaps.several(self.rows(), now=NOW, include_spent=True)
        spent = [g for g in found if g["spent"]]
        self.assertEqual(len(spent), 1)
        self.assertEqual(spent[0]["times"], 2)

    def test_the_batch_and_the_single_pick_agree(self):
        """`jarvis gaps` must show the same first item that reflection would go after on its own."""
        one = gaps.worth_trying(self.rows(), NOW)
        many = gaps.several(self.rows(), now=NOW)
        self.assertEqual(one["asked"], many[0]["asked"])


if __name__ == "__main__":
    unittest.main()
