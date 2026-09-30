"""The evolution engine's failure modes - the ones that made three attempts produce one useless error.

A skill JARVIS tried to build for "tell me the weather in pune" failed three times with
"SyntaxError on line 7: unterminated string literal". None of those attempts had written bad Python. The
model was being cut off mid-string, the fence was being fed to the compiler as if it were code, and the
error it was then asked to fix was one it had never made. These tests are that whole chain.
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tests.helpers import FakeLLM, IsolatedCase  # noqa: E402

from evolution_engine import drafter  # noqa: E402
from evolution_engine.analyzer import CapabilitySpec, make_buildable  # noqa: E402
from evolution_engine.sandbox import asks_for_credentials  # noqa: E402

GOOD = 'SKILL = {"name": "x"}\n\ndef run(request, context):\n    return "hi"\n'


class ExtractTests(unittest.TestCase):
    """What comes back out of a model's answer, finished or not."""

    def test_a_closed_fence_gives_the_code(self):
        self.assertEqual(drafter.extract_code("```python\n" + GOOD + "```").strip(), GOOD.strip())

    def test_an_unfinished_answer_never_hands_back_backticks(self):
        """The bug: no closing fence meant the whole answer came back, ``` and all, and the compiler
        blamed line 1. Every truncated draft failed as 'invalid syntax' at the fence."""
        cut = '```python\nimport re\n\nSKILL = {"name": "weather", "description": "Get the weath'
        out = drafter.extract_code(cut)
        self.assertNotIn("```", out)
        self.assertTrue(out.startswith("import re"))

    def test_a_bare_fence_with_no_language_is_stripped_too(self):
        self.assertNotIn("```", drafter.extract_code("```\n" + GOOD + "```"))

    def test_an_unfenced_answer_is_taken_as_is(self):
        self.assertEqual(drafter.extract_code(GOOD).strip(), GOOD.strip())

    def test_the_block_with_run_in_it_wins_over_a_longer_one(self):
        text = "```python\n# notes\n" + "x = 1\n" * 40 + "```\n```python\n" + GOOD + "```"
        self.assertIn("def run", drafter.extract_code(text))


class CutOffTests(unittest.TestCase):
    """Two signals, because neither is reliable on its own."""

    class Model:
        def __init__(self, finish=""):
            self.last_finish = finish

    def test_the_provider_saying_length_is_enough(self):
        self.assertTrue(drafter.was_cut_off(self.Model("length"), "anything at all"))

    def test_an_unclosed_fence_is_enough_on_its_own(self):
        """A local model may report nothing at all, so the shape of the answer has to carry it."""
        self.assertTrue(drafter.was_cut_off(self.Model("stop"), "```python\nimport re"))

    def test_a_finished_answer_is_not_cut_off(self):
        self.assertFalse(drafter.was_cut_off(self.Model("stop"), "```python\n" + GOOD + "```"))

    def test_a_model_that_reports_nothing_and_finished_cleanly_is_fine(self):
        self.assertFalse(drafter.was_cut_off(self.Model(), GOOD))


class RoomTests(unittest.TestCase):
    """A draft that ran out of room is not a bad draft - it is a request that needed more."""

    class Cramped:
        """Cut off until it is given enough room, then it answers properly."""

        def __init__(self, enough):
            self.enough = enough
            self.asked = []
            self.last_finish = ""

        def complete(self, messages=None, temperature=0.2, max_tokens=900, role=None, **_kw):
            self.asked.append(max_tokens)
            if max_tokens < self.enough:
                self.last_finish = "length"
                return '```python\nimport re\n\nSKILL = {"name": "weath'
            self.last_finish = "stop"
            return "```python\n" + GOOD + "```"

    def spec(self):
        return CapabilitySpec(kind="skill", name="x", description="d", triggers=[r"\bx\b"],
                              test_inputs=["x"], plan="p")

    def test_it_asks_again_with_more_room(self):
        model = self.Cramped(enough=drafter.ROOM * 2)
        code = drafter.draft_skill(model, self.spec(), "do a thing")
        self.assertGreater(len(model.asked), 1)
        self.assertGreater(model.asked[-1], model.asked[0])
        self.assertIn("def run", code)
        self.assertNotIn("```", code)

    def test_it_does_not_ask_twice_when_the_first_answer_was_whole(self):
        model = self.Cramped(enough=1)
        drafter.draft_skill(model, self.spec(), "do a thing")
        self.assertEqual(len(model.asked), 1)

    def test_it_gives_up_growing_rather_than_forever(self):
        model = self.Cramped(enough=10 ** 9)
        drafter.draft_skill(model, self.spec(), "do a thing")
        self.assertEqual(len(model.asked), drafter.GROWTHS + 1)
        self.assertLessEqual(max(model.asked), drafter.CEILING)

    def test_something_with_a_screen_starts_with_more_room(self):
        plain = self.Cramped(enough=1)
        drafter.draft_skill(plain, self.spec(), "count the vowels")
        withui = self.Cramped(enough=1)
        drafter.draft_skill(withui, self.spec(), "build me a water tracker app")
        self.assertGreater(withui.asked[0], plain.asked[0])

    def test_the_forge_asks_for_the_coder_brain(self):
        seen = {}

        class Watching(self.Cramped):
            def complete(self, messages=None, temperature=0.2, max_tokens=900, role=None, **_kw):
                seen["role"] = role
                return super().complete(messages, temperature, max_tokens, role, **_kw)

        drafter.draft_skill(Watching(enough=1), self.spec(), "do a thing")
        self.assertEqual(seen["role"], "coder")


class BuildableTests(unittest.TestCase):
    """A build that cannot possibly verify must never start."""

    def test_a_spec_with_no_triggers_is_given_some(self):
        """The engine writes the spec's triggers into the draft, so an empty list is a guaranteed
        contract failure that redrafting can never fix. It burned three attempts finding that out."""
        spec = CapabilitySpec(kind="skill", name="chit_chat", description="Reply to a greeting.",
                              triggers=[], test_inputs=[], plan="")
        fixed = make_buildable(spec, "give yourself a voice")
        self.assertTrue(fixed.triggers)
        self.assertTrue(all(isinstance(t, str) and t.strip() for t in fixed.triggers))

    def test_a_placeholder_name_is_replaced_with_one_about_the_request(self):
        spec = CapabilitySpec(kind="skill", name="chit_chat", description="Reply to a greeting.",
                              triggers=[], test_inputs=[], plan="")
        self.assertNotEqual(make_buildable(spec, "count the vowels in a word").name, "chit_chat")

    def test_an_empty_plan_and_inputs_are_filled_in(self):
        spec = CapabilitySpec(kind="skill", name="thing", description="", triggers=[r"\bx\b"],
                              test_inputs=[], plan="")
        fixed = make_buildable(spec, "roll two dice")
        self.assertTrue(fixed.test_inputs)
        self.assertGreater(len(fixed.plan), 15)
        self.assertTrue(fixed.description.strip())

    def test_a_good_spec_is_left_exactly_as_it_is(self):
        spec = CapabilitySpec(kind="skill", name="dice", description="Roll dice.", triggers=[r"\bdice\b"],
                              test_inputs=["roll two dice"], plan="Use the random module to roll.")
        self.assertEqual(make_buildable(spec, "roll two dice"), spec)


class CredentialTests(unittest.TestCase):
    """A skill that only ever asks for an API key has been described, not built."""

    def test_a_skill_that_only_demands_a_key_is_not_a_working_skill(self):
        said = asks_for_credentials([{"output": "I need an OpenWeatherMap API key to fetch weather data."}])
        self.assertTrue(said)
        self.assertIn("no key", said)

    def test_asking_to_sign_up_counts_too(self):
        self.assertTrue(asks_for_credentials([{"output": "Please sign up at example.com first."}]))

    def test_a_skill_that_answers_is_left_alone(self):
        self.assertEqual(asks_for_credentials([{"output": "Pune: 26C, patchy rain, humidity 75%."}]), "")

    def test_one_good_answer_is_enough_to_keep_it(self):
        """Some inputs legitimately have nothing to report; only a skill that NEVER works is rejected."""
        self.assertEqual(asks_for_credentials([{"output": "Pune: 26C"},
                                               {"output": "I need an API key for that city."}]), "")

    def test_nothing_at_all_is_not_a_credential_problem(self):
        self.assertEqual(asks_for_credentials([]), "")


class ContractMessageTests(unittest.TestCase):
    """Feedback a model can act on, rather than a restatement of the rule it thought it followed."""

    def test_the_trigger_complaint_says_what_was_actually_there(self):
        import types

        from core.contract import contract_problems

        module = types.ModuleType("m")
        module.SKILL = {"name": "x", "description": "d", "triggers": []}
        module.run = lambda request, context: "x"
        problems = " ".join(contract_problems(module))
        self.assertIn("triggers", problems)
        self.assertIn("[]", problems)


class RoutingTests(unittest.TestCase):
    """A newly built skill is no use if an older one keeps answering instead."""

    def test_the_weather_somewhere_else_is_not_the_morning_briefing(self):
        from core.skill_loader import SkillRegistry

        registry = SkillRegistry()
        registry.reload()
        named = [s.name for s, _ in registry.match("what's the weather in reykjavik")]
        self.assertNotIn("briefing", named)
        here = [s.name for s, _ in registry.match("what's the weather")]
        self.assertIn("briefing", here)


class TruncationReportedTests(IsolatedCase):
    """The router has to pass the reason on, or none of the above can happen."""

    def test_a_provider_that_ran_out_of_room_says_so(self):
        from core.config import load_settings
        from core.llm_router import LLMRouter

        class Provider:
            model = "fake"
            last_usage: dict = {}

            def __init__(self, finish):
                self.last_finish = finish

            def available(self):
                return True, ""

            def chat(self, messages, temperature, max_tokens, json_schema=None, progress=None):
                return "half an ans"

        settings = load_settings()
        settings.data["llm"]["fallback_order"] = ["groq"]
        router = LLMRouter(settings, providers={"groq": Provider("length")})
        router.complete("anything")
        self.assertEqual(router.last_finish, "length")

    def test_a_clean_finish_is_reported_as_such(self):
        """Otherwise every draft would look truncated and the drafter would ask twice for everything."""
        from core.config import load_settings
        from core.llm_router import LLMRouter

        class Provider:
            model = "fake"
            last_usage: dict = {}
            last_finish = "stop"

            def available(self):
                return True, ""

            def chat(self, messages, temperature, max_tokens, json_schema=None, progress=None):
                return "a whole answer"

        settings = load_settings()
        settings.data["llm"]["fallback_order"] = ["groq"]
        router = LLMRouter(settings, providers={"groq": Provider()})
        router.complete("anything")
        self.assertEqual(router.last_finish, "stop")


if __name__ == "__main__":
    unittest.main()
