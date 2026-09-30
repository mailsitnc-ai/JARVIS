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


if __name__ == "__main__":
    unittest.main()
