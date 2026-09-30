import datetime
import unittest

from core.agenda import AgendaStore, from_iso, next_run, to_iso
from core.config import load_settings
from core.orchestrator import Jarvis
from core.skill_loader import SkillRegistry
from memory.store import MemoryStore
from tests.helpers import FakeLLM, IsolatedCase

BASE = datetime.datetime(2026, 1, 1, 10, 0, 0)


class ScheduleTests(unittest.TestCase):
    def test_next_run_interval_daily_once(self):
        self.assertEqual(next_run({"type": "interval", "seconds": 300}, BASE),
                         BASE + datetime.timedelta(seconds=300))
        self.assertEqual(next_run({"type": "interval", "seconds": 5}, BASE),
                         BASE + datetime.timedelta(seconds=30))  # floored at 30s
        self.assertEqual(next_run({"type": "daily", "time": "18:00"}, BASE).hour, 18)   # later today
        rolled = next_run({"type": "daily", "time": "08:00"}, BASE)                     # already past -> tomorrow
        self.assertEqual((rolled.day, rolled.hour), (2, 8))
        self.assertEqual(next_run({"type": "once", "at": to_iso(BASE)},
                                  datetime.datetime(2026, 1, 1, 9, 0, 0)), BASE)


class AgendaStoreTests(IsolatedCase):
    def store(self):
        return AgendaStore(self.tmp / "agenda.json")

    def test_add_due_and_reschedule(self):
        store = self.store()
        task = store.add("T", "do it", {"type": "interval", "seconds": 60}, at=BASE)
        self.assertEqual(len(store.list()), 1)
        self.assertEqual(store.due(BASE), [])                       # next_run is BASE+60, not due yet
        later = BASE + datetime.timedelta(seconds=61)
        self.assertEqual([t["id"] for t in store.due(later)], [task["id"]])
        store.mark_ran(task["id"], "ok", later)
        again = store.get(task["id"])
        self.assertEqual(again["runs"], 1)
        self.assertEqual(from_iso(again["next_run"]), later + datetime.timedelta(seconds=60))

    def test_once_disables_after_running(self):
        store = self.store()
        t = store.add("O", "once", {"type": "once", "at": to_iso(BASE)}, at=BASE)
        store.mark_ran(t["id"], "done", BASE)
        self.assertFalse(store.get(t["id"])["enabled"])

    def test_remove_and_master_switch(self):
        store = self.store()
        t = store.add("T", "x", {"type": "interval", "seconds": 60})
        self.assertTrue(store.remove(t["id"]))
        self.assertEqual(store.list(), [])
        self.assertTrue(store.enabled())     # default on
        store.set_enabled(False)
        self.assertFalse(AgendaStore(self.tmp / "agenda.json").enabled())  # persisted


class ReflectTests(IsolatedCase):
    def make(self):
        return Jarvis(load_settings(), llm=FakeLLM(), registry=SkillRegistry(self.tmp / "skills"),
                      memory=MemoryStore(self.tmp / "memory"))

    def test_reflect_with_nothing_to_mend_and_nothing_missed_says_so(self):
        """It used to stop at "no evolved skills yet". Now it goes on to look for a gap, finds no
        request he was ever refused, and says that instead - without calling a model to find out."""
        jarvis = self.make()
        said = jarvis.reflect().lower()
        self.assertIn("none failing", said)
        self.assertIn("nothing he has asked for", said)

    def test_reflect_builds_the_thing_he_kept_asking_for_and_never_got(self):
        jarvis = self.make()
        for _ in range(2):
            jarvis.memory.record("transcribe this audio file", "I couldn't build that capability yet.",
                                 None, "evolution-failed", "fake")
        built = []

        class Built:
            kind = "skill"
            reused = False
            detail = ""
            skill = type("S", (), {"name": "transcribe_audio"})()

        jarvis.evolution.handle_missing = lambda request, build_only=False: (
            built.append((request, build_only)) or Built())
        said = jarvis.reflect()
        self.assertEqual(len(built), 1)
        self.assertIn("transcribe", built[0][0])
        self.assertTrue(built[0][1], "an unattended pass may build a skill but must not run it")
        self.assertIn("transcribe_audio", said)

    def test_a_gap_it_has_already_had_its_turn_at_is_not_retried(self):
        from core import gaps

        jarvis = self.make()
        for _ in range(2):
            jarvis.memory.record("transcribe this audio file", "couldn't", None, "evolution-failed", "fake")
        gaps.note_attempt("transcribe this audio file", "failed")
        jarvis.evolution.handle_missing = lambda *a, **k: self.fail("should not have tried again")
        self.assertIn("nothing he has asked for", jarvis.reflect().lower())

    def test_run_agenda_task_routes_reflection(self):
        jarvis = self.make()
        result = jarvis.run_agenda_task({"kind": "reflection", "title": "r", "prompt": "__reflect__"})
        self.assertIn("reflection", result.lower())


class DeferTests(IsolatedCase):
    def test_deferring_moves_the_next_run_without_counting_it_as_run(self):
        store = AgendaStore(self.tmp / "agenda.json")
        task = store.add("nightly", "tidy up", {"type": "interval", "seconds": 300}, at=BASE)
        store.defer(task["id"], BASE + datetime.timedelta(minutes=10))
        after = store.get(task["id"])
        self.assertEqual(after["runs"], 0)
        self.assertIsNone(after["last_run"])
        self.assertGreater(from_iso(after["next_run"]), BASE + datetime.timedelta(minutes=10))

    def test_deferring_a_one_shot_does_not_lose_it_or_spin_on_it(self):
        store = AgendaStore(self.tmp / "agenda.json")
        task = store.add("once", "do it", {"type": "once", "at": to_iso(BASE)}, at=BASE)
        store.defer(task["id"], BASE)
        after = store.get(task["id"])
        self.assertTrue(after["enabled"])
        self.assertEqual(from_iso(after["next_run"]), BASE + datetime.timedelta(hours=1))


class SchedulerTests(IsolatedCase):
    """The loop that was missing: the agenda has always been able to hold tasks, and nothing ever ran them."""

    class Engine:
        def __init__(self, store, autonomy):
            self.agenda = store
            self.ran = []
            self.permissions = type("P", (), {"autonomy": lambda _self: autonomy})()

        def run_agenda_task(self, task):
            self.ran.append(task["id"])
            return "did it"

    def store(self):
        return AgendaStore(self.tmp / "agenda.json")

    def test_a_due_task_is_run_and_marked(self):
        from core.agenda import work

        store = self.store()
        task = store.add("tidy", "tidy up", {"type": "interval", "seconds": 300}, at=BASE)
        engine = self.Engine(store, autonomy=True)
        said = work(engine, BASE + datetime.timedelta(minutes=10))
        self.assertEqual(engine.ran, [task["id"]])
        self.assertEqual(store.get(task["id"])["runs"], 1)
        self.assertIn("did it", said[0])

    def test_a_task_that_is_not_due_is_left_alone(self):
        from core.agenda import work

        store = self.store()
        store.add("tidy", "tidy up", {"type": "interval", "seconds": 3600}, at=BASE)
        engine = self.Engine(store, autonomy=True)
        self.assertEqual(work(engine, BASE + datetime.timedelta(minutes=1)), [])

    def test_an_ordinary_task_waits_for_autonomy_and_does_not_spin(self):
        from core.agenda import work

        store = self.store()
        task = store.add("email", "email everyone", {"type": "interval", "seconds": 300}, at=BASE)
        engine = self.Engine(store, autonomy=False)
        at = BASE + datetime.timedelta(minutes=10)
        self.assertEqual(work(engine, at), [])
        self.assertEqual(engine.ran, [])
        self.assertGreater(from_iso(store.get(task["id"])["next_run"]), at)   # deferred, not retried at once

    def test_reflection_runs_whether_or_not_autonomy_is_on(self):
        """Needing permission to think about yourself would mean self-improvement is off by default."""
        from core.agenda import work

        store = self.store()
        task = store.add("Self-reflection", "__reflect__", {"type": "interval", "seconds": 300},
                         kind="reflection", at=BASE)
        engine = self.Engine(store, autonomy=False)
        work(engine, BASE + datetime.timedelta(minutes=10))
        self.assertEqual(engine.ran, [task["id"]])

    def test_the_scheduler_being_switched_off_stops_everything(self):
        from core.agenda import work

        store = self.store()
        store.add("tidy", "tidy up", {"type": "interval", "seconds": 300}, at=BASE)
        store.set_enabled(False)
        self.assertEqual(work(self.Engine(store, autonomy=True), BASE + datetime.timedelta(minutes=10)), [])

    def test_a_task_that_throws_is_recorded_and_the_rest_still_run(self):
        from core.agenda import work

        store = self.store()
        first = store.add("bad", "explode", {"type": "interval", "seconds": 300}, at=BASE)
        second = store.add("good", "behave", {"type": "interval", "seconds": 300}, at=BASE)
        engine = self.Engine(store, autonomy=True)

        def run(task):
            if task["id"] == first["id"]:
                raise RuntimeError("boom")
            engine.ran.append(task["id"])
            return "did it"

        engine.run_agenda_task = run
        work(engine, BASE + datetime.timedelta(minutes=10))
        self.assertEqual(engine.ran, [second["id"]])
        self.assertIn("boom", store.get(first["id"])["last_result"])


if __name__ == "__main__":
    unittest.main()
