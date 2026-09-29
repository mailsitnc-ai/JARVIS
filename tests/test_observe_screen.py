"""Asking JARVIS about the screen: the right question, and nothing left on disk."""
import importlib.util
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "skills" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Broker:
    """Stands in for the permission broker: hands over a frame, or refuses."""

    def __init__(self, frame=b"\xff\xd8jpeg", why=""):
        self.frame, self.why, self.asked = frame, why, 0

    def glance(self):
        self.asked += 1
        return (self.frame, "") if self.frame else (None, self.why)


class QuestionTests(unittest.TestCase):
    def setUp(self):
        self.skill = load("observe_screen")

    def test_an_error_gets_asked_about_as_an_error(self):
        ask = self.skill.question_for("jarvis what is this error")
        self.assertIn("error", ask.lower())
        self.assertIn("first thing to try", ask)

    def test_a_summary_is_asked_for_as_a_summary(self):
        self.assertIn("Summarise", self.skill.question_for("summarise this page"))

    def test_the_browser_is_named_as_a_browser(self):
        self.assertIn("web browser", self.skill.question_for("what's on my browser"))

    def test_anything_else_still_gets_a_sensible_question(self):
        ask = self.skill.question_for("what am I looking at")
        self.assertIn("Describe what is on this screen", ask)

    def test_your_own_words_are_always_passed_on(self):
        """The model should answer what was asked, not a paraphrase of it."""
        for said in ("what is this error", "summarise this", "what am I looking at"):
            with self.subTest(said=said):
                self.assertIn(said, self.skill.question_for(said))

    def test_the_triggers_catch_the_everyday_phrasings(self):
        import re
        patterns = [re.compile(p, re.IGNORECASE) for p in self.skill.SKILL["triggers"]]
        for said in ("what's on my screen", "what is this error", "read my screen",
                     "summarise this page", "what am I looking at", "describe my browser"):
            with self.subTest(said=said):
                self.assertTrue(any(p.search(said) for p in patterns), said)


class LookingTests(unittest.TestCase):
    def setUp(self):
        self.skill = load("observe_screen")
        self.seen = {}

        def describe(raw, question="", kind="jpeg"):
            self.seen["raw"], self.seen["question"], self.seen["kind"] = raw, question, kind
            return "A terminal with a stack trace."
        import core.vision as vision
        self.was = (vision.available, vision.describe_bytes)
        vision.available = lambda: True
        vision.describe_bytes = describe
        self.addCleanup(lambda: setattr(vision, "available", self.was[0]))
        self.addCleanup(lambda: setattr(vision, "describe_bytes", self.was[1]))

    def test_the_frame_goes_to_the_model_and_the_answer_comes_back(self):
        broker = Broker()
        out = self.skill.run("what is this error", {"actions": broker})
        self.assertEqual(out, "A terminal with a stack trace.")
        self.assertEqual(broker.asked, 1)
        self.assertEqual(self.seen["raw"], b"\xff\xd8jpeg")
        self.assertEqual(self.seen["kind"], "jpeg")
        self.assertIn("error", self.seen["question"].lower())

    def test_nothing_is_written_anywhere(self):
        """The old one saved a PNG into Pictures for every question. This one names no file at all.

        Checked against the code rather than the text, so the prose is free to explain itself."""
        import ast

        tree = ast.parse((ROOT / "skills" / "observe_screen.py").read_text())
        called = {node.func.attr for node in ast.walk(tree)
                  if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)}
        for leftover in ("screenshot", "write_bytes", "write_text", "save", "open"):
            self.assertNotIn(leftover, called)

    def test_a_refusal_is_passed_on_in_its_own_words(self):
        broker = Broker(frame=None, why="You said no to screen access.")
        self.assertEqual(self.skill.run("what's on my screen", {"actions": broker}),
                         "You said no to screen access.")

    def test_no_vision_model_says_so_instead_of_failing(self):
        import core.vision as vision
        vision.available = lambda: False
        out = self.skill.run("what's on my screen", {"actions": Broker()})
        self.assertIn("setkey gemini", out)

    def test_a_dry_run_looks_at_nothing(self):
        broker = Broker()
        out = self.skill.run("what's on my screen", {"dry_run": True, "actions": broker})
        self.assertIn("Would look at the screen", out)
        self.assertEqual(broker.asked, 0)


if __name__ == "__main__":
    unittest.main()
