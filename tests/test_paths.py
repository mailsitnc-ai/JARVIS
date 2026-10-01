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


class SaveTargetTests(unittest.TestCase):
    """Where a file the user asked for actually lands."""

    def test_a_folder_he_names_is_the_folder_it_goes_in(self):
        self.assertEqual(paths.save_target("soda_can.png", "put it on my desktop"),
                         Path.home() / "Desktop" / "soda_can.png")
        self.assertEqual(paths.save_target("notes.txt", "save it in my documents"),
                         Path.home() / "Documents" / "notes.txt")

    def test_a_bare_name_goes_somewhere_visible_not_into_the_source_tree(self):
        """This is the bug: "soda_can.png" was written relative to wherever JARVIS was running - its own
        repository - and the reply said it had been saved. It had been. Just not anywhere he'd look."""
        landed = paths.save_target("soda_can.png", "make me a soda can image")
        self.assertEqual(landed, Path.home() / "Desktop" / "soda_can.png")
        self.assertNotIn("JARVIS/soda_can.png", str(landed))

    def test_an_absolute_path_is_always_obeyed(self):
        """He is allowed to mean it."""
        self.assertEqual(paths.save_target("/tmp/explicit.png", "put it on my desktop"),
                         Path("/tmp/explicit.png"))

    def test_a_tilde_path_is_expanded_not_treated_as_relative(self):
        self.assertEqual(paths.save_target("~/Pictures/y.png", ""), Path.home() / "Pictures" / "y.png")

    def test_the_folder_words_people_actually_use(self):
        for said, folder in (("on my desktop", "Desktop"), ("in my downloads", "Downloads"),
                             ("to my pictures", "Pictures"), ("in my photos", "Pictures"),
                             ("in my docs", "Documents")):
            self.assertEqual(paths.folder_in(f"save it {said}"), Path.home() / folder, said)

    def test_no_folder_named_means_none_found(self):
        self.assertIsNone(paths.folder_in("make me a soda can image"))


class BrokerSaveTests(unittest.TestCase):
    def test_the_broker_puts_a_bare_name_where_he_said(self):
        from core.actions import ActionBroker

        broker = ActionBroker(dry_run=True, request="save it in my documents")
        self.assertIn(str(Path.home() / "Documents" / "notes.txt"),
                      broker.write_file("notes.txt", "hello"))

    def test_a_broker_told_nothing_still_avoids_the_source_tree(self):
        from core.actions import ActionBroker

        broker = ActionBroker(dry_run=True)
        self.assertIn(str(Path.home() / "Desktop"), broker.write_file("notes.txt", "hello"))


if __name__ == "__main__":
    unittest.main()
