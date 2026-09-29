"""What JARVIS remembers you were doing, and how it says it back."""
import importlib.util
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import journal  # noqa: E402

HOUR = 3600.0
DAY = 86400.0


def entry(asked, ago, now=1_000_000.0, answer=""):
    return {"at": now - ago, "asked": asked, "answer": answer, "where": ""}


class SayingItBackTests(unittest.TestCase):
    """The part that turns entries into English. No disk, no clock."""

    now = 1_000_000.0

    def test_nothing_written_down_says_so_kindly(self):
        self.assertIn("nothing written down", journal.recap([], self.now).lower())

    def test_one_thing_is_said_as_one_thing(self):
        out = journal.recap([entry("send a message to mum", 300)], self.now)
        self.assertIn("send a message to mum", out)
        self.assertIn("minutes ago", out)

    def test_several_things_are_listed_newest_last(self):
        entries = [entry("open google", 5 * HOUR), entry("write a poem", 2 * HOUR),
                   entry("check the battery", 60)]
        out = journal.recap(entries, self.now)
        self.assertIn("3 things", out)
        self.assertLess(out.index("open google"), out.index("check the battery"))

    def test_a_long_day_is_trimmed_to_the_last_handful(self):
        entries = [entry(f"thing {i}", (20 - i) * 60) for i in range(20)]
        out = journal.recap(entries, self.now)
        self.assertIn("20 things", out)
        self.assertEqual(out.count("\n"), 8)          # the header plus eight lines

    def test_the_window_follows_the_question(self):
        entries = [entry("a thing last week", 5 * DAY)]
        self.assertIn("Nothing in that window", journal.recap(entries, self.now, "what did I do today"))
        self.assertIn("a thing last week", journal.recap(entries, self.now, "what did I do this week"))

    def test_even_outside_the_window_it_offers_the_last_thing(self):
        out = journal.recap([entry("a thing last week", 5 * DAY)], self.now, "today")
        self.assertIn("The last thing was", out)
        self.assertIn("5 days ago", out)

    def test_picking_up_where_you_left_off(self):
        entries = [entry("open google", 5 * HOUR),
                   entry("write a poem about the sea", 90, answer="Here it is.")]
        out = journal.carry_on(entries, self.now)
        self.assertIn("write a poem about the sea", out)
        self.assertIn("Here it is.", out)
        self.assertNotIn("open google", out)

    def test_picking_up_nothing(self):
        self.assertIn("don't have anything", journal.carry_on([], self.now))

    def test_how_long_ago_in_words(self):
        for seconds, words in ((10, "just now"), (600, "10 minutes ago"), (3600, "an hour ago"),
                               (4 * HOUR, "4 hours ago"), (DAY + 60, "yesterday"),
                               (3 * DAY, "3 days ago")):
            with self.subTest(seconds=seconds):
                self.assertEqual(journal.when_words(seconds), words)


class KeepingTests(unittest.TestCase):
    def setUp(self):
        import tempfile

        self.folder = Path(tempfile.mkdtemp())
        self.was = journal._store
        journal._store = lambda: self.folder / "journal.jsonl"
        self.addCleanup(lambda: setattr(journal, "_store", self.was))

    def test_what_goes_in_comes_out(self):
        journal.note("open google", "Opening Google.")
        journal.note("write a poem", "Here it is.")
        got = journal.read()
        self.assertEqual([e["asked"] for e in got], ["open google", "write a poem"])
        self.assertEqual(got[0]["answer"], "Opening Google.")

    def test_an_empty_request_is_not_worth_keeping(self):
        self.assertIsNone(journal.note("   "))
        self.assertEqual(journal.read(), [])

    def test_old_lines_are_dropped(self):
        journal.note("ancient", "", when=time.time() - (journal.DAYS + 2) * DAY)
        journal.note("recent", "")
        self.assertEqual([e["asked"] for e in journal.read()], ["recent"])

    def test_a_corrupt_line_does_not_lose_the_rest(self):
        journal.note("before", "")
        with journal._store().open("a", encoding="utf-8") as fh:
            fh.write("{not json at all\n")
        journal.note("after", "")
        self.assertEqual([e["asked"] for e in journal.read()], ["before", "after"])

    def test_a_very_long_answer_is_cut_to_size(self):
        journal.note("write an essay", "x" * 5000)
        self.assertEqual(len(journal.read()[0]["answer"]), journal.ANSWER)

    def test_forgetting(self):
        journal.note("a", "")
        journal.note("b", "")
        self.assertEqual(journal.forget(), 2)
        self.assertEqual(journal.read(), [])


class SkillTests(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location("wwid", ROOT / "skills" / "what_was_i_doing.py")
        self.skill = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.skill)

    def test_the_triggers_catch_the_everyday_phrasings(self):
        import re
        patterns = [re.compile(p, re.IGNORECASE) for p in self.skill.SKILL["triggers"]]
        for said in ("what was I doing", "where was I", "what did you do today",
                     "pick up where we left off", "what have I asked you",
                     "forget what I was doing"):
            with self.subTest(said=said):
                self.assertTrue(any(p.search(said) for p in patterns), said)

    def test_a_dry_run_reads_nothing_and_forgets_nothing(self):
        wiped = []
        was = journal.forget
        journal.forget = lambda: wiped.append(1) or 1
        try:
            out = self.skill.run("forget what I was doing", {"dry_run": True})
        finally:
            journal.forget = was
        self.assertIn("Would forget", out)
        self.assertEqual(wiped, [])


if __name__ == "__main__":
    unittest.main()
