"""What counts as a path, and - just as importantly - what doesn't."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import paths  # noqa: E402


class FindingTests(unittest.TestCase):
    def test_the_three_ways_a_path_starts(self):
        for sentence, want in (
                (r"fix C:\Users\me\app.py please", r"C:\Users\me\app.py"),
                ("fix /Users/shivam/Desktop/app.py please", "/Users/shivam/Desktop/app.py"),
                ("fix ~/Desktop/app.py please", "~/Desktop/app.py"),
                ("open /etc/hosts", "/etc/hosts"),
                ("read /Volumes/Backup/notes.txt", "/Volumes/Backup/notes.txt")):
            with self.subTest(sentence=sentence):
                self.assertEqual(paths.find(sentence), want)

    def test_things_that_are_not_paths(self):
        """A slash is in a lot of English, and in every URL ever written."""
        for sentence in ("open https://google.com/search now", "is it and/or both",
                         "the deadline is 12/05/2026", "a 50/50 chance",
                         "see http://127.0.0.1:8766/state", "nothing here at all"):
            with self.subTest(sentence=sentence):
                self.assertEqual(paths.find(sentence), "")

    def test_a_trailing_full_stop_is_punctuation_not_the_path(self):
        self.assertEqual(paths.find("open /Users/me/notes.txt."), "/Users/me/notes.txt")
        self.assertEqual(paths.find("open /Users/me/notes.txt, then close it"),
                         "/Users/me/notes.txt")

    def test_asking_for_a_kind_of_file(self):
        code = "py|js|txt"
        self.assertEqual(paths.find("fix /Users/me/app.py now", code), "/Users/me/app.py")
        self.assertEqual(paths.find(r"fix C:\src\app.py now", code), r"C:\src\app.py")
        self.assertEqual(paths.find("fix ~/src/app.py now", code), "~/src/app.py")
        self.assertEqual(paths.find("open /Users/me/holiday.png", code), "")

    def test_a_path_with_a_space_stops_at_the_space(self):
        self.assertEqual(paths.find("open /Users/me/My Documents/a.txt"), "/Users/me/My")


class ShapeTests(unittest.TestCase):
    def test_what_is_absolute_on_its_own(self):
        for raw in (r"C:\x\y.txt", "/Users/me/y.txt", "~/y.txt", "  /tmp/a  ", "'/tmp/a'"):
            with self.subTest(raw=raw):
                self.assertTrue(paths.is_absolute(raw))

    def test_what_is_not(self):
        for raw in ("notes.txt", "Desktop/notes.txt", "", None, "and/or", "https://x.com/y"):
            with self.subTest(raw=raw):
                self.assertFalse(paths.is_absolute(raw))

    def test_expanding_a_tilde(self):
        self.assertEqual(paths.expand("~/Desktop"), Path.home() / "Desktop")
        self.assertEqual(paths.expand(" '/tmp/a' "), Path("/tmp/a"))


if __name__ == "__main__":
    unittest.main()
