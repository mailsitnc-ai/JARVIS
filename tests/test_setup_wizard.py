"""`jarvis setup` - the interactive first run.

Every test drives the wizard through injected prompts, so the whole flow is exercised without a
terminal, a network or the real keystore (IsolatedCase gives each test its own JARVIS_DATA_DIR).
"""
import os
import unittest
from pathlib import Path

from core import keystore
from core.config import load_settings
from core.setup_wizard import KEY_PROVIDERS, SetupWizard, _key_problem, verify_key
from tests.helpers import IsolatedCase

GOOD = "gsk_" + "a" * 40


class Scripted:
    """A terminal in a list: answers come out in order, output is collected for assertions."""

    def __init__(self, answers=(), secrets=()):
        self.answers = list(answers)
        self.secrets = list(secrets)
        self.lines = []

    def ask(self, prompt):
        self.lines.append(prompt)
        if not self.answers:
            raise EOFError("script exhausted")
        return self.answers.pop(0)

    def ask_secret(self, prompt):
        self.lines.append(prompt)
        if not self.secrets:
            raise EOFError("no secret scripted")
        return self.secrets.pop(0)

    def out(self, text=""):
        self.lines.append(str(text))

    @property
    def text(self):
        return "\n".join(self.lines)


def wizard(script, verifier=None, runner=None, **kwargs):
    return SetupWizard(ask=script.ask, ask_secret=script.ask_secret, out=script.out,
                       settings=load_settings(), verifier=verifier or (lambda *a, **k: (True, "OK")),
                       runner=runner or (lambda command: (0, "")), **kwargs)


class KeyStepTests(IsolatedCase):
    def test_a_working_key_is_stored_and_confirmed(self):
        script = Scripted(answers=["y"], secrets=[GOOD])
        setup = wizard(script, verifier=lambda *a, **k: (True, "OK"))
        setup._one_key("groq")
        self.assertEqual(keystore.stored_key("groq"), GOOD)
        self.assertEqual(setup.result.keys, ["groq"])
        self.assertIn("[ok] groq replied", script.text)
        # The key itself is never echoed back - only its shape.
        self.assertNotIn(GOOD, script.text)
        self.assertIn("44 chars, starts 'gsk_aaa'", script.text)

    def test_a_key_the_provider_rejects_is_offered_for_removal(self):
        # The whole reason setup verifies with a real call: a revoked key is indistinguishable from a
        # good one everywhere else, so it shows a tick in `jarvis doctor` and silently drops every
        # request to the next provider.
        script = Scripted(answers=["y", "n", "y"], secrets=[GOOD])
        setup = wizard(script, verifier=lambda *a, **k: (False, "HTTP 403: API key not valid"))
        setup._one_key("gemini")
        self.assertIsNone(keystore.stored_key("gemini"))
        self.assertIn("gemini rejected it: HTTP 403", script.text)
        self.assertIn("gemini key (removed, did not work)", "; ".join(setup.result.skipped))

    def test_a_rejected_key_may_be_kept_but_is_reported_as_a_problem(self):
        script = Scripted(answers=["y", "n", "n"], secrets=[GOOD])
        setup = wizard(script, verifier=lambda *a, **k: (False, "401 unauthorized"))
        setup._one_key("groq")
        self.assertEqual(keystore.stored_key("groq"), GOOD)       # the user insisted
        self.assertEqual(setup.result.problems, ["the stored groq key does not work"])

    def test_a_second_paste_is_offered_after_a_rejection(self):
        attempts = []

        def verifier(provider, settings=None, **k):
            attempts.append(keystore.stored_key(provider))
            return (len(attempts) > 1, "OK" if len(attempts) > 1 else "401 unauthorized")

        script = Scripted(answers=["y", "y"], secrets=["gsk_" + "b" * 40, GOOD])
        setup = wizard(script, verifier=verifier)
        setup._one_key("groq")
        self.assertEqual(len(attempts), 2)
        self.assertEqual(keystore.stored_key("groq"), GOOD)
        self.assertEqual(setup.result.keys, ["groq"])

    def test_a_control_character_paste_is_caught_before_it_is_stored(self):
        # Ctrl+V in a terminal inserts a literal 0x16 instead of pasting. Storing that produces an
        # opaque 401 much later, so it is rejected at the prompt.
        script = Scripted(answers=["y"], secrets=["\x16", GOOD])
        setup = wizard(script)
        setup._one_key("groq")
        self.assertIn("control characters", script.text)
        self.assertEqual(keystore.stored_key("groq"), GOOD)

    def test_three_bad_pastes_give_up_without_storing_anything(self):
        script = Scripted(answers=["y"], secrets=["short", "also bad", "\x16"])
        setup = wizard(script)
        setup._one_key("groq")
        self.assertIsNone(keystore.stored_key("groq"))
        self.assertIn("jarvis setkey groq --show", script.text)
        self.assertIn("groq key (bad paste)", "; ".join(setup.result.skipped))

    def test_declining_keeps_the_key_already_stored(self):
        keystore.store_key("groq", GOOD)
        script = Scripted(answers=["n"])
        setup = wizard(script)
        setup._one_key("groq")
        self.assertEqual(keystore.stored_key("groq"), GOOD)
        self.assertIn("a key is already stored", script.text)
        self.assertEqual(setup.result.keys, ["groq (kept existing)"])

    def test_declining_with_nothing_stored_points_at_setkey(self):
        script = Scripted(answers=["n"])
        setup = wizard(script)
        setup._one_key("gemini")
        self.assertIn("jarvis setkey gemini", script.text)
        self.assertEqual(setup.result.skipped, ["gemini key"])

    def test_an_environment_variable_that_shadows_the_paste_is_called_out(self):
        # keystore.get_key prefers $GROQ_API_KEY, so with a stale export the key you just pasted is
        # saved, confirmed, and then never used. Setup says so rather than letting it look fine.
        os.environ["GROQ_API_KEY"] = "env-key-wins-over-stored"
        script = Scripted(answers=["y"], secrets=[GOOD])
        setup = wizard(script)
        setup._one_key("groq")
        self.assertIn("$GROQ_API_KEY is set in this shell and WINS", script.text)
        self.assertIn("unset it or keep using it", "; ".join(setup.result.notes))

    def test_the_key_step_asks_about_every_cloud_provider(self):
        script = Scripted(answers=["n"] * len(KEY_PROVIDERS))
        setup = wizard(script)
        setup.step_keys()
        for provider, (where, _blurb) in KEY_PROVIDERS.items():
            self.assertIn(where, script.text, provider)
        self.assertEqual(len(setup.result.skipped), len(KEY_PROVIDERS))


class WholeRunTests(IsolatedCase):
    def test_defaults_mode_answers_no_to_everything_and_touches_nothing(self):
        script = Scripted()
        setup = wizard(script, assume_no=True)
        self.assertEqual(setup.run(), 0)
        self.assertIsNone(keystore.stored_key("groq"))
        self.assertIn("== Done ==", script.text)
        self.assertIn("none - local model only", script.text)
        self.assertIn("jarvis doctor --live", script.text)

    def test_a_full_run_stores_both_keys_and_reports_success(self):
        script = Scripted(answers=["n",            # optional extras
                                   "y", "y",       # paste groq, paste gemini
                                   "n",            # don't pull the model
                                   "n",            # leave permissions at ask
                                   "n"],           # no startup
                          secrets=[GOOD, "AIza" + "c" * 35])
        setup = wizard(script, verifier=lambda *a, **k: (True, "OK"))
        self.assertEqual(setup.run(), 0)
        self.assertEqual(setup.result.keys, ["groq", "gemini"])
        self.assertEqual(keystore.stored_key("groq"), GOOD)
        self.assertIn("Step 6 of 6", script.text)

    def test_ctrl_c_mid_run_keeps_what_was_saved_and_says_how_to_resume(self):
        script = Scripted(answers=["n", "y"], secrets=[GOOD])  # runs dry during the gemini question
        setup = wizard(script, verifier=lambda *a, **k: (True, "OK"))
        self.assertEqual(setup.run(), 1)
        self.assertEqual(keystore.stored_key("groq"), GOOD)    # the groq answer survives
        self.assertIn("re-run `jarvis setup` to finish", script.text)

    def test_a_problem_makes_the_run_exit_non_zero(self):
        script = Scripted(answers=["n", "y", "n", "n", "n", "n", "n", "n"], secrets=[GOOD])
        setup = wizard(script, verifier=lambda *a, **k: (False, "401"))
        self.assertEqual(setup.run(), 1)
        self.assertIn("[!] the stored groq key does not work", script.text)

    def test_failing_extras_are_reported_without_stopping_setup(self):
        script = Scripted(answers=["y"])
        setup = wizard(script, runner=lambda command: (1, "error: externally-managed-environment"))
        setup.step_dependencies()
        self.assertIn("python3 -m venv .venv", script.text)
        self.assertIn("optional extras did not install", "; ".join(setup.result.problems))

    def test_permissions_can_be_pre_allowed_and_otherwise_stay_at_ask(self):
        from core.permissions import PermissionRegistry

        script = Scripted(answers=["y"])
        setup = wizard(script)
        setup.step_permissions()
        registry = PermissionRegistry()
        self.assertEqual(registry.state("open"), "allow")
        self.assertEqual(registry.state("read_files"), "allow")
        self.assertEqual(registry.state("write_files"), "ask")   # never pre-allowed
        self.assertEqual(registry.state("camera"), "ask")


class VerifyKeyTests(IsolatedCase):
    def test_an_unknown_provider_is_reported_not_raised(self):
        ok, detail = verify_key("not-a-provider")
        self.assertFalse(ok)
        self.assertIn("unknown provider", detail)

    def test_a_provider_with_no_key_fails_cleanly(self):
        # No network: with no key stored, the provider raises ProviderUnavailable (an LLMError) before
        # any request goes out, and verify_key turns that into a reason rather than a traceback.
        ok, detail = verify_key("groq", load_settings())
        self.assertFalse(ok)
        self.assertTrue(detail)

    def test_key_problem_names_what_is_wrong(self):
        self.assertIn("empty", _key_problem(""))
        self.assertIn("control characters", _key_problem("abc\x16def-and-more-chars"))
        self.assertIn("too short", _key_problem("short"))
        self.assertIsNone(_key_problem(GOOD))


class InstallerTests(unittest.TestCase):
    """The files someone downloads before any of the above can run."""

    root = Path(__file__).resolve().parent.parent

    def test_both_installers_ship_and_hand_over_to_setup(self):
        for name in ("install.sh", "install.ps1"):
            script = (self.root / name).read_text(encoding="utf-8")
            self.assertIn("setup", script, name)
        self.assertTrue(os.access(self.root / "install.sh", os.X_OK), "install.sh must be executable")

    def test_the_shell_installer_isolates_the_data_dir_when_it_runs_tests(self):
        # The suite writes fake keys and config; without JARVIS_DATA_DIR it would overwrite the real
        # keys.json of anyone who installs over an existing copy.
        script = (self.root / "install.sh").read_text(encoding="utf-8")
        self.assertIn("JARVIS_DATA_DIR=", script)

    def test_the_shell_installer_prefers_a_python_that_has_tkinter(self):
        # Picking by version alone lands on a fresh `brew install python@3.15` - newest, on PATH, and
        # with no Tcl/Tk - while the 3.12 beside it has both. Two passes: with tkinter, then without.
        script = (self.root / "install.sh").read_text(encoding="utf-8")
        self.assertIn("pick_python 1", script)
        self.assertIn("pick_python 0", script)
        self.assertIn("import tkinter", script)

    def test_setup_is_a_real_cli_command(self):
        from core.cli import build_parser

        args = build_parser().parse_args(["setup", "--keys-only"])
        self.assertTrue(args.keys_only)
        self.assertTrue(callable(args.func))


if __name__ == "__main__":
    unittest.main()
