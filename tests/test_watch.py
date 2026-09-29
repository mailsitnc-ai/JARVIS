"""Watching things: what counts as happened, and what gets remembered."""
import importlib.util
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import watch  # noqa: E402


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "skills" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class VerdictTests(unittest.TestCase):
    """The pure part: a reading in, a verdict out. No clock, no disk."""

    def file(self):
        return {"kind": "file", "what": "~/Downloads", "said": "the download", "seen": None,
                "still_since": 0.0, "since": 0.0}

    def test_a_file_that_is_not_there_yet_has_not_happened(self):
        fired, _ = watch.verdict(self.file(), None, 100.0)
        self.assertFalse(fired)

    def test_a_file_still_growing_has_not_finished(self):
        """The whole point: a download is not done the moment the file appears."""
        w = self.file()
        self.assertFalse(watch.verdict(w, 1000, 100.0)[0])
        self.assertFalse(watch.verdict(w, 5000, 102.0)[0])     # bigger: still coming
        self.assertFalse(watch.verdict(w, 9000, 104.0)[0])

    def test_a_file_that_has_stopped_growing_has_finished(self):
        w = self.file()
        watch.verdict(w, 9000, 100.0)
        self.assertFalse(watch.verdict(w, 9000, 103.0)[0])     # held still, but not long enough
        fired, words = watch.verdict(w, 9000, 100.0 + watch.SETTLE + 1)
        self.assertTrue(fired)
        self.assertIn("the download", words)
        self.assertIn("9,000", words)

    def test_a_file_that_starts_growing_again_is_not_finished(self):
        w = self.file()
        watch.verdict(w, 9000, 100.0)
        watch.verdict(w, 12000, 104.0)                          # a second file, or it resumed
        self.assertFalse(watch.verdict(w, 12000, 105.0)[0])

    def test_a_command_must_be_seen_running_before_it_can_finish(self):
        """Otherwise 'tell me when the build finishes' fires instantly, before it has started."""
        w = {"kind": "command", "what": "npm", "said": "the build", "seen": None, "since": 0.0}
        self.assertFalse(watch.verdict(w, False, 100.0)[0])     # never seen: say nothing
        self.assertFalse(watch.verdict(w, True, 110.0)[0])      # there it is
        fired, words = watch.verdict(w, False, 120.0)
        self.assertTrue(fired)
        self.assertIn("the build", words)

    def test_a_page_is_compared_with_how_it_first_looked(self):
        w = {"kind": "page", "what": "https://x.com", "said": "the page", "seen": None, "since": 0.0}
        self.assertFalse(watch.verdict(w, "aaa", 100.0)[0])     # first sight: the baseline
        self.assertFalse(watch.verdict(w, "aaa", 200.0)[0])
        fired, words = watch.verdict(w, "bbb", 300.0)
        self.assertTrue(fired)
        self.assertIn("changed", words)

    def test_a_page_that_could_not_be_fetched_says_nothing(self):
        w = {"kind": "page", "what": "https://x.com", "said": "the page", "seen": "aaa", "since": 0.0}
        self.assertFalse(watch.verdict(w, None, 100.0)[0])

    def test_a_watch_nobody_satisfies_is_eventually_dropped(self):
        self.assertFalse(watch.stale({"since": 100.0}, 100.0 + watch.PATIENCE - 1))
        self.assertTrue(watch.stale({"since": 100.0}, 100.0 + watch.PATIENCE + 1))

    def test_a_kind_it_does_not_know_never_fires(self):
        self.assertEqual(watch.verdict({"kind": "weather"}, 42, 1.0), (False, ""))


class ReadingTests(unittest.TestCase):
    def test_a_folder_reads_as_its_newest_file(self):
        import tempfile

        with tempfile.TemporaryDirectory() as folder:
            self.assertIsNone(watch.read_file(folder))          # empty: nothing to report
            (Path(folder) / "part.zip").write_bytes(b"x" * 120)
            self.assertEqual(watch.read_file(folder), 120)

    def test_a_file_that_is_not_there(self):
        self.assertIsNone(watch.read_file("/no/such/file/at/all.txt"))

    def test_a_dotfile_does_not_count_as_the_download(self):
        import tempfile

        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / ".DS_Store").write_bytes(b"x" * 99)
            self.assertIsNone(watch.read_file(folder))


class AskingTests(unittest.TestCase):
    def setUp(self):
        self.skill = load("watch_for")

    def test_what_it_makes_of_what_you_say(self):
        for said, kind, what in (
                ("tell me when the download's done", "file", "~/Downloads"),
                ("let me know when /Users/me/big.zip is finished", "file", "/Users/me/big.zip"),
                ("tell me when the build finishes", "command", "build"),
                ("tell me when npm finishes", "command", "npm"),
                ("tell me when https://x.com/jobs changes", "page", "https://x.com/jobs")):
            with self.subTest(said=said):
                got_kind, got_what, _ = self.skill.plan(said)
                self.assertEqual((got_kind, got_what), (kind, what))

    def test_the_download_means_what_is_arriving_not_what_arrived(self):
        """The reference resolver rewrites "the download" into the last file it saw - usually one
        that finished hours ago, and a watch on a finished file fires at once and lies."""
        kind, what, said = self.skill.plan(
            "tell me when the download /Users/me/Downloads/old-screenshot.png is done")
        self.assertEqual((kind, what), ("file", "~/Downloads"))
        self.assertIn("the download", said)

    def test_a_named_file_outside_downloads_is_still_taken_at_its_word(self):
        kind, what, _ = self.skill.plan("tell me when /Users/me/big.zip is finished")
        self.assertEqual((kind, what), ("file", "/Users/me/big.zip"))

    def test_something_it_cannot_watch_says_what_it_can(self):
        kind, _, why = self.skill.plan("tell me when it rains")
        self.assertEqual(kind, "")
        self.assertIn("file or download", why)

    def test_the_triggers_catch_the_everyday_phrasings(self):
        import re
        patterns = [re.compile(p, re.IGNORECASE) for p in self.skill.SKILL["triggers"]]
        for said in ("tell me when the download's done", "let me know when the build finishes",
                     "notify me when it's done", "keep an eye on that page",
                     "what are you watching", "stop watching that"):
            with self.subTest(said=said):
                self.assertTrue(any(p.search(said) for p in patterns), said)

    def test_a_dry_run_promises_nothing(self):
        added = []
        was = watch.add
        watch.add = lambda *a, **k: added.append(a)
        try:
            out = self.skill.run("tell me when the download's done", {"dry_run": True})
        finally:
            watch.add = was
        self.assertIn("Would watch", out)
        self.assertEqual(added, [])


if __name__ == "__main__":
    unittest.main()
