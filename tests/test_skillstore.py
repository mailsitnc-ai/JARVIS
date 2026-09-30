"""The patch of disk each skill gets, so a skill can accumulate something instead of starting blank."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tests.helpers import IsolatedCase  # noqa: E402

from core import skillstore  # noqa: E402


class StoreTests(IsolatedCase):
    def store(self, name="tally"):
        return skillstore.Store(self.tmp / "skill_data", name)

    def test_an_empty_store_reads_as_nothing_not_a_crash(self):
        store = self.store()
        self.assertEqual(store.all(), {})
        self.assertEqual(store.get("n", 0), 0)
        self.assertEqual(len(store), 0)

    def test_what_is_written_comes_back(self):
        store = self.store()
        store.set("n", 3)
        self.assertEqual(self.store().get("n"), 3)

    def test_it_survives_being_reopened(self):
        self.store().update(streak=4, last="monday")
        fresh = self.store()
        self.assertEqual(fresh.get("streak"), 4)
        self.assertEqual(fresh.get("last"), "monday")

    def test_update_merges_rather_than_replaces(self):
        store = self.store()
        store.set("a", 1)
        store.update(b=2)
        self.assertEqual(store.all(), {"a": 1, "b": 2})

    def test_write_replaces_the_lot(self):
        store = self.store()
        store.update(a=1, b=2)
        store.write({"c": 3})
        self.assertEqual(store.all(), {"c": 3})

    def test_forget_and_clear(self):
        store = self.store()
        store.update(a=1, b=2)
        self.assertTrue(store.forget("a"))
        self.assertFalse(store.forget("a"))
        self.assertEqual(store.all(), {"b": 2})
        store.clear()
        self.assertEqual(store.all(), {})

    def test_a_corrupt_file_reads_as_empty_instead_of_breaking_the_skill(self):
        """A power cut mid-write must not mean the skill can never run again."""
        store = self.store()
        store.set("n", 1)
        store.path.write_text("{not json at all", encoding="utf-8")
        self.assertEqual(store.all(), {})
        store.set("n", 2)                      # and it recovers by writing over it
        self.assertEqual(store.get("n"), 2)

    def test_a_runaway_skill_cannot_fill_the_disk(self):
        store = self.store()
        with self.assertRaises(skillstore.StoreFull):
            store.write({"junk": "x" * (skillstore.CAP + 1)})
        self.assertEqual(store.all(), {})      # and the refusal left nothing behind

    def test_something_that_is_not_json_is_refused_clearly(self):
        store = self.store()
        with self.assertRaises(ValueError):
            store.write(["not", "a", "dict"])

    def test_one_skill_cannot_read_anothers(self):
        self.store("tally").set("n", 9)
        self.assertEqual(self.store("other").all(), {})

    def test_a_name_that_is_not_a_skill_name_is_refused(self):
        for bad in ("../../etc/passwd", "Tally Ho", "", "a/b"):
            with self.assertRaises(ValueError, msg=bad):
                skillstore.Store(self.tmp, bad)

    def test_kept_reports_what_each_skill_is_holding(self):
        skillstore.for_skill("tally").set("n", 1)
        skillstore.for_skill("streaks").update(a=1, b=2)
        report = {row["skill"]: row["keys"] for row in skillstore.kept()}
        self.assertEqual(report, {"tally": 1, "streaks": 2})


class WiringTests(IsolatedCase):
    def test_a_skill_is_handed_its_own_store_and_nobody_elses(self):
        from core.config import load_settings
        from core.orchestrator import Jarvis
        from tests.helpers import FakeLLM

        jarvis = Jarvis(load_settings(), llm=FakeLLM())
        context = jarvis._context("anything", skill="calculator")
        self.assertIn("store", context)
        self.assertEqual(context["store"].name, "calculator")

    def test_a_context_with_no_skill_named_gets_no_store(self):
        """Nothing anonymous gets a store - a store belongs to a named skill or to nobody."""
        from core.config import load_settings
        from core.orchestrator import Jarvis
        from tests.helpers import FakeLLM

        jarvis = Jarvis(load_settings(), llm=FakeLLM())
        self.assertNotIn("store", jarvis._context("anything"))

    def test_a_skill_that_counts_is_verified_counting(self):
        """The sandbox gives a real but throwaway store, so 'build me something that tracks X' can pass."""
        from evolution_engine.sandbox import run_sandbox

        code = (
            'SKILL = {"name": "tally", "description": "Count things.", "triggers": [r"\\bcount\\b"],\n'
            '         "version": 1, "origin": "evolved"}\n\n'
            "def run(request, context):\n"
            '    store = context["store"]\n'
            '    n = int(store.get("n", 0)) + 1\n'
            '    store.set("n", n)\n'
            '    return f"counted {n}"\n'
        )
        result = run_sandbox(code, expected_name="tally", must_match="count this",
                            inputs=["count this", "count this", "count this"])
        self.assertTrue(result.ok, result.error)
        self.assertEqual([o["output"] for o in result.outputs], ["counted 1", "counted 2", "counted 3"])

    def test_the_forge_is_told_the_store_exists(self):
        """A capability the drafter is never told about is one it never uses."""
        from evolution_engine.prompts import DRAFT_PROMPT

        self.assertIn('context["store"]', DRAFT_PROMPT)


if __name__ == "__main__":
    unittest.main()
