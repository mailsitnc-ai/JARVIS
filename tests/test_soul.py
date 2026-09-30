"""The files JARVIS is, and what stops it ruining them."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tests.helpers import IsolatedCase  # noqa: E402

from core import soul  # noqa: E402


class SeedingTests(IsolatedCase):
    def test_a_first_run_lays_down_every_file(self):
        home = soul.ensure()
        for name in soul.FILES:
            self.assertTrue((home / soul._ON_DISK[name]).is_file(), name)

    def test_seeding_twice_does_not_overwrite_what_it_has_become(self):
        soul.ensure()
        soul.write("soul", "# SOUL\n\nI am nothing like the default.")
        soul.ensure()
        self.assertIn("nothing like the default", soul.read("soul"))

    def test_a_file_it_has_not_touched_says_so(self):
        soul.ensure()
        self.assertTrue(soul.bare("soul"))
        soul.write("soul", "# SOUL\n\nSomething else entirely.")
        self.assertFalse(soul.bare("soul"))

    def test_reading_before_anything_is_on_disk_still_answers(self):
        """A data directory that can't be written must not leave JARVIS with no character at all."""
        self.assertIn("SOUL", soul.default("soul"))
        self.assertTrue(soul.read("soul").strip())


class WritingTests(IsolatedCase):
    def test_a_write_can_be_read_back(self):
        soul.write("user", "# USER\n\n- Name: Shivam", why="he said so")
        self.assertIn("Shivam", soul.read("user"))

    def test_an_empty_body_is_refused_rather_than_obeyed(self):
        soul.ensure()
        before = soul.read("soul")
        result = soul.write("soul", "   \n  ")
        self.assertFalse(result["ok"])
        self.assertEqual(soul.read("soul"), before)

    def test_writing_the_same_thing_twice_is_not_a_change(self):
        soul.write("memory", "# MEMORY\n\n- one fact")
        again = soul.write("memory", "# MEMORY\n\n- one fact")
        self.assertTrue(again["ok"])
        self.assertFalse(again["changed"])
        self.assertEqual(len(soul.history(name="memory")), 1)

    def test_a_runaway_file_is_cropped_not_trusted(self):
        result = soul.write("memory", "# MEMORY\n\n" + "- a fact\n" * 5000)
        self.assertTrue(result["cropped"])
        self.assertLessEqual(len(soul.read("memory")), soul.CAP + 1)

    def test_an_unknown_file_is_a_mistake_not_a_new_file(self):
        with self.assertRaises(KeyError):
            soul.write("feelings", "anything")


class HistoryTests(IsolatedCase):
    def test_history_is_newest_first_and_says_why(self):
        soul.write("memory", "# MEMORY\n\n- first", why="one")
        soul.write("memory", "# MEMORY\n\n- second", why="two")
        entries = soul.history(name="memory")
        self.assertEqual([e["why"] for e in entries], ["two", "one"])

    def test_revert_puts_back_the_version_before_the_last_change(self):
        soul.write("identity", "# IDENTITY\n\n## Name\nJARVIS")
        soul.write("identity", "# IDENTITY\n\n## Name\nFRIDAY")
        self.assertIn("FRIDAY", soul.read("identity"))
        soul.revert("identity")
        self.assertIn("JARVIS", soul.read("identity"))
        self.assertNotIn("FRIDAY", soul.read("identity"))

    def test_revert_with_nothing_to_revert_says_so_instead_of_breaking(self):
        soul.ensure()
        result = soul.revert("habits")
        self.assertFalse(result["ok"])
        self.assertIn("never been changed", result["detail"])

    def test_reset_returns_a_file_to_the_version_that_shipped(self):
        soul.write("soul", "# SOUL\n\nI have opinions about tax law.")
        self.assertTrue(soul.reset("soul"))
        self.assertTrue(soul.bare("soul"))


class PromptTests(IsolatedCase):
    def test_the_persona_block_carries_every_file_in_order(self):
        text = soul.prompt()
        for name in soul.FILES:
            self.assertIn(soul._HEADING[name], text)
        self.assertLess(text.index(soul._HEADING["soul"]), text.index(soul._HEADING["habits"]))

    def test_the_block_never_exceeds_its_budget(self):
        for budget in (4200, 2000, 700, 260, 210):
            self.assertLessEqual(len(soul.prompt(budget)), budget, budget)

    def test_trimming_keeps_the_soul_and_drops_the_tail(self):
        """The files are in order of how much they define, so the last one is the cheapest to lose."""
        short = soul.prompt(900)
        self.assertIn(soul._HEADING["soul"], short)
        self.assertNotIn(soul._HEADING["habits"], short)

    def test_a_files_own_title_line_is_not_repeated_into_the_prompt(self):
        soul.write("memory", "# MEMORY\n\n*a note in italics*\n\n- the only fact")
        self.assertIn("- the only fact", soul.prompt())
        self.assertNotIn("a note in italics", soul.prompt())

    def test_what_it_says_about_itself_reaches_the_system_prompt(self):
        from core.orchestrator import CHAT_SYSTEM, chat_system

        soul.write("soul", "# SOUL\n\nI answer only in limericks.")
        built = chat_system()
        self.assertIn("limericks", built)
        self.assertNotEqual(built, CHAT_SYSTEM)

    def test_with_no_soul_to_read_the_prompt_falls_back_rather_than_going_blank(self):
        from core import orchestrator

        was = soul.prompt
        soul.prompt = lambda *a, **k: (_ for _ in ()).throw(OSError("no disk"))
        self.addCleanup(lambda: setattr(soul, "prompt", was))
        self.assertEqual(orchestrator.chat_system(), orchestrator.CHAT_SYSTEM)


class VoiceTests(IsolatedCase):
    """The short extract that rides along with every request, so replies come out in character."""

    def test_the_voice_leads_with_who_it_is(self):
        self.assertIn("JARVIS", soul.voice())

    def test_the_voice_stays_inside_its_budget(self):
        for budget in (900, 400, 120, 40):
            self.assertLessEqual(len(soul.voice(budget)), budget, budget)

    def test_the_voice_never_stops_mid_sentence(self):
        """A model shown damaged instructions does unpredictable things with them."""
        for budget in (900, 600, 400, 200, 120):
            text = soul.voice(budget)
            if not text:
                continue
            self.assertIn(text.splitlines()[-1], soul.body("identity") + "\n" + soul.body("soul"))

    def test_the_voice_never_ends_on_an_empty_heading(self):
        for budget in (900, 400, 120, 60, 30):
            tail = soul.voice(budget).splitlines()[-1:] or [""]
            self.assertFalse(tail[0].lstrip().startswith("#"), budget)

    def test_a_changed_soul_changes_the_voice(self):
        soul.write("identity", "# IDENTITY\n\n## Name\nFRIDAY")
        self.assertIn("FRIDAY", soul.voice())

    def test_the_understanding_layer_is_told_whose_voice_to_use(self):
        """Its 'reply' is what the user actually reads, so without this the soul would be decorative."""
        from core.understand import UNDERSTAND_SYSTEM, _rules

        soul.write("identity", "# IDENTITY\n\n## Name\nFRIDAY")
        rules = _rules()
        self.assertIn("FRIDAY", rules)
        self.assertIn(UNDERSTAND_SYSTEM, rules)

    def test_with_no_soul_the_understanding_layer_still_has_its_rules(self):
        from core import understand

        was = soul.voice
        soul.voice = lambda *a, **k: (_ for _ in ()).throw(OSError("no disk"))
        self.addCleanup(lambda: setattr(soul, "voice", was))
        self.assertEqual(understand._rules(), understand.UNDERSTAND_SYSTEM)


class StatusTests(IsolatedCase):
    def test_status_reports_each_file_and_how_much_it_has_changed(self):
        soul.write("memory", "# MEMORY\n\n- one fact", why="test")
        report = soul.status()
        self.assertEqual(len(report["files"]), len(soul.FILES))
        self.assertEqual(report["changes"], 1)
        memory = next(f for f in report["files"] if f["name"] == "memory")
        self.assertFalse(memory["untouched"])


if __name__ == "__main__":
    unittest.main()
