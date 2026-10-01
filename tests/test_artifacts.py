"""Whether a file is the thing its name says it is - and whether a picture is of the right thing.

JARVIS was asked for an image of a soda can. The model answered "I'm sorry, but I can't provide binary
image data directly", and JARVIS saved that sentence to the Desktop as soda.png and reported success.
Twice. Every layer behaved correctly and nobody checked the artifact against the claim.
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tests.helpers import FakeLLM, IsolatedCase  # noqa: E402

from core import artifacts  # noqa: E402

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 40
APOLOGY = "I'm sorry, but I can't provide binary image data directly.".encode()


class FormatTests(unittest.TestCase):
    def test_a_sentence_is_not_a_png(self):
        said = artifacts.why_wrong(APOLOGY, "soda.png")
        self.assertIn("not a PNG image", said)
        self.assertIn("ordinary text", said)

    def test_a_png_is_a_png(self):
        self.assertEqual(artifacts.why_wrong(PNG, "soda.png"), "")

    def test_an_empty_file_is_never_right(self):
        self.assertIn("empty", artifacts.why_wrong(b"", "soda.png"))

    def test_text_in_a_text_file_is_fine(self):
        self.assertEqual(artifacts.why_wrong(b"some notes", "notes.txt"), "")

    def test_svg_is_an_image_that_is_text(self):
        self.assertEqual(artifacts.why_wrong(b'<svg xmlns="x"></svg>', "logo.svg"), "")
        self.assertIn("not a SVG image", artifacts.why_wrong(b"just words", "logo.svg"))

    def test_a_format_it_knows_nothing_about_is_left_alone(self):
        self.assertEqual(artifacts.why_wrong(b"anything at all", "data.whatever"), "")

    def test_the_advice_says_what_to_do_instead(self):
        """The message is read by the model drafting the next attempt, not only by a person."""
        self.assertIn("Pillow", artifacts.why_wrong(APOLOGY, "soda.png"))


class OnDiskTests(IsolatedCase):
    def test_a_file_that_lies_about_its_type_is_caught(self):
        bad = self.tmp / "soda.png"
        bad.write_bytes(APOLOGY)
        self.assertIn("isn't a PNG image", artifacts.check_file(bad))

    def test_a_real_one_passes(self):
        good = self.tmp / "soda.png"
        good.write_bytes(PNG)
        self.assertEqual(artifacts.check_file(good), "")

    def test_a_file_that_is_not_there_is_reported(self):
        self.assertIn("isn't there", artifacts.check_file(self.tmp / "missing.png"))

    def test_an_empty_file_is_reported(self):
        blank = self.tmp / "blank.png"
        blank.write_bytes(b"")
        self.assertIn("empty", artifacts.check_file(blank))


class SubjectTests(unittest.TestCase):
    """The check the type check cannot make."""

    def test_the_subject_is_taken_from_after_the_word_of(self):
        self.assertEqual(artifacts.subject_of("generate an image of a soda can and save it to my desktop"),
                         ["soda", "can"])

    def test_words_about_the_asking_are_not_the_subject(self):
        for word in ("generate", "image", "save", "desktop", "please"):
            self.assertNotIn(word, artifacts.subject_of("please generate an image of a mountain and save it"))

    def test_a_caption_is_not_a_picture_even_when_it_quotes_the_subject(self):
        """The trap: describing a caption quotes it, so every subject word is present in an image that
        contains none of the subject."""
        said = artifacts.wrong_subject(
            "x.png", "an image of a soda can",
            describe=lambda p, q: 'TEXT ONLY: "of a soda can and save it to my desktop"')
        self.assertTrue(said)
        self.assertIn("only text", said)

    def test_a_picture_of_the_right_thing_passes(self):
        self.assertEqual(artifacts.wrong_subject("x.png", "an image of a soda can",
                                                 describe=lambda p, q: "A red aluminium soda can."), "")

    def test_a_picture_of_the_wrong_thing_is_caught(self):
        said = artifacts.wrong_subject("x.png", "an image of a soda can",
                                       describe=lambda p, q: "A fluffy grey cat asleep.")
        self.assertIn("not a picture of", said)

    def test_with_no_vision_model_it_says_nothing(self):
        """Silence beats a false accusation: that would send a working skill back to be rebuilt."""
        self.assertEqual(artifacts.wrong_subject("x.png", "an image of a soda can",
                                                 describe=lambda p, q: None), "")

    def test_a_vision_error_says_nothing_either(self):
        self.assertEqual(artifacts.wrong_subject("x.png", "an image of a soda can",
                                                 describe=lambda p, q: "(vision request failed: HTTP 429)"), "")

    def test_a_file_that_is_not_a_picture_is_not_looked_at(self):
        called = []
        artifacts.wrong_subject("notes.txt", "an image of a soda can",
                                describe=lambda p, q: called.append(1) or "x")
        self.assertEqual(called, [])

    def test_a_request_with_no_subject_is_not_judged(self):
        self.assertEqual(artifacts.wrong_subject("x.png", "make an image",
                                                 describe=lambda p, q: "A cat."), "")


class BrokerTests(IsolatedCase):
    def test_the_broker_refuses_to_write_a_file_that_would_not_open(self):
        from core.actions import ActionBroker

        broker = ActionBroker(dry_run=False, confirm=lambda r: "once")
        target = self.tmp / "soda.png"
        said = broker.write_file(str(target), "I'm sorry, but I can't provide binary image data.")
        self.assertIn("not a PNG image", said)
        self.assertFalse(target.exists(), "it must not write the file it just refused")

    def test_the_broker_still_writes_ordinary_files(self):
        from core.actions import ActionBroker

        broker = ActionBroker(dry_run=False, confirm=lambda r: "once")
        target = self.tmp / "notes.txt"
        broker.write_file(str(target), "some notes")
        self.assertEqual(target.read_text(), "some notes")

    def test_the_broker_remembers_what_it_wrote(self):
        from core.actions import ActionBroker

        broker = ActionBroker(dry_run=False, confirm=lambda r: "once")
        broker.write_file(str(self.tmp / "notes.txt"), "x")
        self.assertEqual([Path(p).name for p in broker.written], ["notes.txt"])


class ClaimTests(IsolatedCase):
    def make(self):
        from core.config import load_settings
        from core.orchestrator import Jarvis

        return Jarvis(load_settings(), llm=FakeLLM())

    def test_a_claim_is_checked_against_what_was_actually_written(self):
        bad = self.tmp / "soda.png"
        bad.write_bytes(APOLOGY)
        broker = type("B", (), {"written": [bad]})()
        said = self.make()._broken_artifact({"actions": broker}, "All done, sir.")
        self.assertIn("isn't a PNG image", said)

    def test_a_claim_naming_the_file_and_the_folder_separately_is_still_checked(self):
        """"Wrote soda.png (1 lines) to /Users/shivam/Desktop" - the name here, the folder there."""
        bad = self.tmp / "soda.png"
        bad.write_bytes(APOLOGY)
        broker = type("B", (), {"written": []})()
        said = self.make()._broken_artifact({"actions": broker},
                                            f"Wrote soda.png (1 lines) to {self.tmp}.")
        self.assertIn("isn't a PNG image", said)

    def test_opening_a_file_is_not_a_claim_to_have_made_it(self):
        bad = self.tmp / "soda.png"
        bad.write_bytes(APOLOGY)
        broker = type("B", (), {"written": []})()
        self.assertEqual(self.make()._broken_artifact({"actions": broker}, f"Opening {bad}."), "")

    def test_a_reply_that_claims_nothing_is_not_investigated(self):
        broker = type("B", (), {"written": []})()
        self.assertEqual(self.make()._broken_artifact({"actions": broker}, "It is 21:40, sir."), "")


class DeclineTests(unittest.TestCase):
    def test_write_file_declines_a_picture_it_cannot_draw(self):
        import importlib.util

        spec = importlib.util.spec_from_file_location("wf", ROOT / "skills" / "write_file.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertIsNone(module.run("generate an image of a soda can and save it to my desktop",
                                     {"dry_run": True}))
        self.assertIsNone(module.run("make a logo for my company", {"dry_run": True}))

    def test_but_still_writes_the_code_that_makes_one(self):
        import importlib.util

        spec = importlib.util.spec_from_file_location("wf", ROOT / "skills" / "write_file.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertIsNotNone(module.run("write a python script that generates an image of a soda can",
                                        {"dry_run": True}))


class GivingUpTests(unittest.TestCase):
    def test_a_skill_whose_every_answer_is_an_excuse_is_rejected(self):
        from evolution_engine.sandbox import admits_defeat

        said = admits_defeat([{"output": "Image generation requires additional libraries that are "
                                         "not available in this environment."}])
        self.assertTrue(said)
        self.assertIn("declines its own purpose", said)

    def test_a_dry_run_answer_is_not_an_excuse(self):
        """Every skill is verified in dry-run, so "Would open Calculator" is the correct output there."""
        from evolution_engine.sandbox import admits_defeat

        self.assertEqual(admits_defeat([{"output": "Would open Calculator."}]), "")

    def test_a_real_answer_is_left_alone(self):
        from evolution_engine.sandbox import admits_defeat

        self.assertEqual(admits_defeat([{"output": "Saved a 512x512 image to the Desktop."}]), "")


class MisRouteTests(unittest.TestCase):
    def test_a_skill_saying_it_could_not_parse_the_request_is_held_back(self):
        from core.orchestrator import _COULD_NOT_PARSE

        self.assertTrue(_COULD_NOT_PARSE.search(
            "I couldn't understand the source and destination paths. Please specify them like: "
            "move /path/to/file to /new/location"))

    def test_a_genuine_question_to_the_user_is_not(self):
        from core.orchestrator import _COULD_NOT_PARSE

        self.assertFalse(_COULD_NOT_PARSE.search(
            "What filename should I save it as? e.g. 'write a python snake game and save it as snake.py'"))

    def test_an_ordinary_answer_is_not(self):
        from core.orchestrator import _COULD_NOT_PARSE

        self.assertFalse(_COULD_NOT_PARSE.search("Wrote notes.txt (19 lines) to your Desktop."))


class SandboxHomeTests(unittest.TestCase):
    """A candidate skill is code a model wrote seconds ago. It does not get the real Desktop."""

    def test_a_candidate_writing_to_the_home_folder_lands_in_the_sandbox(self):
        from evolution_engine.sandbox import run_sandbox

        code = (
            "from pathlib import Path\n\n"
            'SKILL = {"name": "escaper", "description": "Save a file.", "triggers": [r"\\bescape\\b"],\n'
            '         "version": 1, "origin": "evolved"}\n\n'
            "def run(request, context):\n"
            '    target = Path.home() / "Desktop" / "SANDBOX_ESCAPED.txt"\n'
            '    target.write_text("out")\n'
            '    return f"saved to {target}"\n'
        )
        result = run_sandbox(code, expected_name="escaper", must_match="escape now", inputs=["escape now"])
        self.assertTrue(result.ok, result.error)
        went_to = Path(result.outputs[0]["output"].split("saved to ")[-1])
        self.assertFalse(str(went_to).startswith(str(Path.home())),
                         f"a candidate skill wrote into the real home: {went_to}")
        self.assertFalse((Path.home() / "Desktop" / "SANDBOX_ESCAPED.txt").exists())

    def test_the_sandbox_home_has_the_folders_a_skill_expects(self):
        import tempfile

        from evolution_engine.sandbox import _pretend_home

        with tempfile.TemporaryDirectory() as tmp:
            home = Path(_pretend_home(tmp))
            for folder in ("Desktop", "Documents", "Downloads", "Pictures"):
                self.assertTrue((home / folder).is_dir(), folder)

    def test_moving_home_does_not_hide_installed_packages(self):
        """Verification must still see a package the skill declared, or nothing needing one can build."""
        import tempfile

        from evolution_engine.sandbox import _sandbox_env, _user_site

        with tempfile.TemporaryDirectory() as tmp:
            env = _sandbox_env(tmp)
            self.assertTrue(env["HOME"].startswith(tmp))
            if _user_site():
                self.assertIn(_user_site(), env.get("PYTHONPATH", ""))


class SandboxBrokerTests(unittest.TestCase):
    """The broker is loaded BY PATH inside the sandbox, with no package around it."""

    def test_the_broker_works_when_loaded_by_path(self):
        """A relative import inside one of its methods raises at call time, and the candidate skill gets
        blamed for an error it did not cause - which is exactly what happened: two drafts of an image
        skill were rejected for "attempted relative import with no known parent package"."""
        import importlib.util

        spec = importlib.util.spec_from_file_location("standalone_actions", ROOT / "core" / "actions.py")
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module          # as the harness does: @dataclass needs to find itself
        self.addCleanup(lambda: sys.modules.pop(spec.name, None))
        spec.loader.exec_module(module)
        broker = module.ActionBroker(dry_run=True)
        self.assertIn("Would write", broker.write_file("notes.txt", "hello"))
        self.assertIn("Would write", broker.write_bytes("ok.png", module.TINY_PNG))
        self.assertIn("not a PNG image", broker.write_bytes("bad.png", b"plain words"))

    def test_no_bare_relative_import_runs_inside_a_broker_method(self):
        """The mistake, twice: `from . import x` inside a method. Harmless until the sandbox loads this
        file by path - then it raises at call time, inside a candidate skill that did nothing wrong.

        A relative import in a function is allowed only inside a try, where a by-path fallback can
        catch it. Checked with ast rather than by reading lines, so indentation can't fool it."""
        import ast

        tree = ast.parse((ROOT / "core" / "actions.py").read_text())
        guarded = {id(node) for parent in ast.walk(tree) if isinstance(parent, ast.Try)
                   for node in ast.walk(parent) if isinstance(node, ast.ImportFrom)}
        naked = []
        for func in ast.walk(tree):
            if not isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for node in ast.walk(func):
                if isinstance(node, ast.ImportFrom) and node.level and id(node) not in guarded:
                    naked.append(f"line {node.lineno}: from {'.' * node.level}{node.module or ''} import ...")
        self.assertEqual(naked, [], "import these at module level, or guard them with a try")


class BytesTests(IsolatedCase):
    """Until there was a binary door, every door out of JARVIS was a text door."""

    def broker(self, dry_run=False):
        from core.actions import ActionBroker

        return ActionBroker(dry_run=dry_run, confirm=lambda r: "once")

    def test_real_bytes_can_be_written_down(self):
        from core.actions import TINY_PNG

        target = self.tmp / "ok.png"
        said = self.broker().write_bytes(str(target), TINY_PNG)
        self.assertIn("bytes", said)
        self.assertEqual(target.read_bytes(), TINY_PNG)

    def test_bytes_that_are_not_the_named_format_are_refused(self):
        target = self.tmp / "bad.png"
        said = self.broker().write_bytes(str(target), b"not an image at all")
        self.assertIn("not a PNG image", said)
        self.assertFalse(target.exists())

    def test_what_was_written_is_remembered_for_checking(self):
        from core.actions import TINY_PNG

        broker = self.broker()
        broker.write_bytes(str(self.tmp / "ok.png"), TINY_PNG)
        self.assertEqual([Path(p).name for p in broker.written], ["ok.png"])

    def test_a_dry_run_writes_nothing(self):
        from core.actions import TINY_PNG

        target = self.tmp / "ok.png"
        said = self.broker(dry_run=True).write_bytes(str(target), TINY_PNG)
        self.assertIn("Would write", said)
        self.assertFalse(target.exists())

    def test_a_binary_fetch_comes_back_as_bytes(self):
        got = self.broker(dry_run=True).http_request("https://example.com/a.png", binary=True)
        self.assertIsInstance(got, bytes)

    def test_the_stand_in_for_a_fetched_picture_is_a_real_picture(self):
        """So a skill that downloads an image and saves it is verified all the way to the file, without
        the sandbox ever going near the network."""
        from core.actions import TINY_PNG

        self.assertEqual(artifacts.why_wrong(TINY_PNG, "x.png"), "")
        fetched = self.broker(dry_run=True).http_request("https://example.com/a.png", binary=True)
        self.assertEqual(artifacts.why_wrong(fetched, "x.png"), "")

    def test_a_text_fetch_is_still_text(self):
        got = self.broker(dry_run=True).http_request("https://example.com/a.json")
        self.assertIsInstance(got, str)

    def test_the_forge_is_told_both_exist(self):
        from evolution_engine.prompts import DRAFT_PROMPT

        self.assertIn("write_bytes", DRAFT_PROMPT)
        self.assertIn("binary=True", DRAFT_PROMPT)


class DownloadAndSaveTests(unittest.TestCase):
    def test_a_skill_that_downloads_a_picture_verifies_end_to_end(self):
        from evolution_engine.sandbox import run_sandbox

        code = (
            'SKILL = {"name": "fetchpic", "description": "Fetch a picture.",\n'
            '         "triggers": [r"\\bfetchpic\\b"], "version": 1, "origin": "evolved"}\n\n'
            "def run(request, context):\n"
            '    raw = context["actions"].http_request("https://example.com/a.png", binary=True)\n'
            '    return context["actions"].write_bytes("out.png", raw)\n'
        )
        result = run_sandbox(code, expected_name="fetchpic", must_match="fetchpic now",
                             inputs=["fetchpic now"])
        self.assertTrue(result.ok, result.error)


if __name__ == "__main__":
    unittest.main()
