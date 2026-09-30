"""Changing JARVIS by telling it to - which file each kind of sentence belongs in."""
import importlib.util
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tests.helpers import IsolatedCase  # noqa: E402

from core import soul  # noqa: E402


def _skill():
    spec = importlib.util.spec_from_file_location("shape_yourself", ROOT / "skills" / "shape_yourself.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


shape = _skill()


class SortingTests(unittest.TestCase):
    """Which file, and what exactly goes in it. No disk."""

    def test_a_fact_goes_to_memory(self):
        self.assertEqual(shape.classify("remember that the deploy key is in 1Password"),
                         ("memory", "the deploy key is in 1Password"))

    def test_a_colon_works_as_well_as_the_word_that(self):
        self.assertEqual(shape.classify("remember: I hate bullet points")[1], "I hate bullet points")

    def test_what_to_call_him_goes_to_identity(self):
        self.assertEqual(shape.classify("call me boss"), ("identity", "boss"))

    def test_its_own_name_goes_to_identity(self):
        self.assertEqual(shape.classify("your name is FRIDAY"), ("identity", "FRIDAY"))

    def test_a_standing_instruction_goes_to_the_soul(self):
        which, what = shape.classify("from now on always show me the diff first")
        self.assertEqual(which, "soul")
        self.assertIn("show me the diff", what)

    def test_being_told_how_to_behave_goes_to_the_soul(self):
        self.assertEqual(shape.classify("be less chatty")[0], "soul")
        self.assertEqual(shape.classify("stop calling me sir")[0], "soul")

    def test_politeness_is_not_part_of_the_instruction(self):
        self.assertEqual(shape.classify("be less chatty please")[1], "be less chatty")

    def test_remember_to_do_something_is_a_reminder_and_is_left_alone(self):
        """The reminders skill must get this one - filed here it would never go off."""
        self.assertEqual(shape.classify("remember to call the dentist"), (None, ""))
        self.assertEqual(shape.classify("from now on remember to call mum"), (None, ""))

    def test_a_question_is_not_an_instruction(self):
        self.assertEqual(shape.classify("what do you remember"), (None, ""))


class WritingTests(IsolatedCase):
    def setUp(self):
        super().setUp()
        soul.ensure()

    def test_a_fact_he_gives_is_written_down_word_for_word(self):
        out = shape.run("remember that the repository is public", {})
        self.assertIn("repository is public", soul.read("memory"))
        self.assertIn("MEMORY.md", out)

    def test_an_instruction_about_manner_lands_in_the_soul_not_in_memory(self):
        shape.run("from now on always confirm before sending", {})
        self.assertIn("confirm before sending", soul.read("soul"))
        self.assertNotIn("confirm before sending", soul.read("memory"))

    def test_the_same_fact_twice_is_not_written_twice(self):
        shape.run("remember that the repository is public", {})
        again = shape.run("remember that the repository is public", {})
        self.assertIn("Already", again)
        self.assertEqual(soul.read("memory").lower().count("repository is public"), 1)

    def test_a_dry_run_says_what_it_would_do_and_does_not(self):
        before = soul.read("memory")
        out = shape.run("remember that the repository is public", {"dry_run": True})
        self.assertIn("Would write", out)
        self.assertEqual(soul.read("memory"), before)

    def test_a_write_is_recorded_so_it_can_be_undone(self):
        shape.run("call me boss", {})
        self.assertIn("boss", soul.read("identity"))
        soul.revert("identity")
        self.assertNotIn("boss", soul.read("identity"))

    def test_a_sentence_that_only_tripped_a_trigger_is_handed_back(self):
        self.assertIsNone(shape.run("remember to water the plants", {}))

    def test_asking_what_it_remembers_reads_the_facts_back(self):
        shape.run("remember that the repository is public", {})
        self.assertIn("repository is public", shape.run("what do you remember", {}))

    def test_asking_what_it_is_like_reads_the_soul_back_not_the_facts(self):
        shape.run("remember that the repository is public", {})
        out = shape.run("what are you like", {})
        self.assertNotIn("repository is public", out)
        self.assertIn("JARVIS", out)

    def test_it_holds_the_skill_contract(self):
        from core.contract import contract_problems

        self.assertEqual(contract_problems(shape), [])


if __name__ == "__main__":
    unittest.main()
