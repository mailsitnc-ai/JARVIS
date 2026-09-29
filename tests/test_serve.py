"""JARVIS with no screen: the engine and the control port, with nothing that needs a desktop."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import serve  # noqa: E402


class Settings:
    def get(self, key, default=None):
        return default


class FakeJarvis:
    def __init__(self, reply="Done, sir.", job=None, blow_up=False):
        self.reply = reply
        self.job = job
        self.blow_up = blow_up
        self.asked = []
        self.registry = type("R", (), {"errors": {}, "skills": {}})()

    def submit(self, request):
        self.asked.append(request)
        if self.blow_up:
            raise RuntimeError("the skill fell over")
        return self.reply, self.job


class AskTests(unittest.TestCase):
    def engine(self, **kwargs):
        headless = serve.Headless(Settings())
        headless.jarvis = FakeJarvis(**kwargs)
        return headless

    def test_a_request_is_run_and_the_words_come_back(self):
        headless = self.engine(reply="80 percent, sir.")
        self.assertEqual(headless.ask("what's my battery"), "80 percent, sir.")
        self.assertEqual(headless.jarvis.asked, ["what's my battery"])

    def test_only_the_words_come_back_not_the_whole_reply(self):
        """The engine hands back a Reply with the skill, route and timings on it; a phone wants the
        sentence, not the object printed out."""
        reply = type("Reply", (), {"text": "It's 16:40.", "skill": "current_time", "route": "trigger"})()
        self.assertEqual(self.engine(reply=reply).ask("what time is it"), "It's 16:40.")

    def test_a_skill_that_has_to_be_built_is_waited_for(self):
        headless = self.engine(reply="Building that now...", job=lambda: "Built it, sir.")
        self.assertEqual(headless.ask("invent something"), "Built it, sir.")

    def test_a_failure_is_reported_rather_than_swallowed(self):
        answer = self.engine(blow_up=True).ask("do the thing")
        self.assertIn("went wrong", answer)
        self.assertIn("fell over", answer)

    def test_before_the_engine_is_up_it_says_so_instead_of_crashing(self):
        self.assertIn("starting up", serve.Headless(Settings()).ask("hello"))


class ApprovalTests(unittest.TestCase):
    """Nobody is sitting at an always-on box, so risky things are asked on the phone or refused."""

    def test_it_asks_whoever_is_on_the_phone(self):
        from core import remote
        asked = []

        class Channel:
            def confirm(self, req):
                asked.append(req)
                return "once"

        saved = remote.current
        remote.current = lambda: Channel()
        try:
            self.assertEqual(serve.Headless(Settings()).confirm("delete a file"), "once")
        finally:
            remote.current = saved
        self.assertEqual(asked, ["delete a file"])

    def test_with_no_one_to_ask_it_refuses(self):
        from core import remote
        saved = remote.current
        remote.current = lambda: None
        try:
            self.assertEqual(serve.Headless(Settings()).confirm("wipe the disk"), "deny")
        finally:
            remote.current = saved


class ControlPortTests(unittest.TestCase):
    """The same commands the panel answers, so the keeper and the command line work here too."""

    def setUp(self):
        self.headless = serve.Headless(Settings())
        self.headless.jarvis = FakeJarvis()
        serve.STOP.clear()
        self.addCleanup(serve.STOP.clear)

    def test_ping_answers_and_says_it_has_no_screen(self):
        out = self.headless.on_command("ping")
        self.assertTrue(out["ok"])
        self.assertTrue(out["headless"])

    def test_a_request_can_be_sent_in(self):
        self.assertEqual(self.headless.on_command("do open my notes")["queued"], "open my notes")

    def test_an_empty_request_is_turned_down(self):
        self.assertFalse(self.headless.on_command("do   ")["ok"])

    def test_stop_stops_it(self):
        self.assertTrue(self.headless.on_command("quit")["ok"])
        self.assertTrue(serve.STOP.is_set())

    def test_show_puts_the_interface_on_the_screen(self):
        """There is no panel any more: 'show' means bring the window up."""
        asked = []
        self.headless.summon = lambda: asked.append(1)
        out = self.headless.on_command("show")
        self.assertTrue(out["ok"])
        self.assertEqual(len(asked), 1)

    def test_stopping_the_work_and_wiping_the_slate_are_both_reachable(self):
        done = []
        self.headless.interrupt = lambda: done.append("interrupt")
        self.headless.forget = lambda: done.append("forget")
        self.headless.on_command("interrupt")
        self.headless.on_command("reset")
        self.assertEqual(done, ["interrupt", "forget"])

    def test_nonsense_is_refused(self):
        self.assertFalse(self.headless.on_command("make me a sandwich")["ok"])

    def test_the_shortcuts_can_be_checked_from_outside(self):
        self.headless.shortcut_check = lambda: {"ok": True, "shortcuts": {}}
        self.assertTrue(self.headless.on_command("shortcuts")["ok"])


class JournalTests(unittest.TestCase):
    """Every channel comes through `ask`, so everything should end up written down once."""

    def test_what_was_asked_and_answered_is_kept(self):
        kept = []
        from core import journal

        was = journal.note
        journal.note = lambda asked, answer="", **k: kept.append((asked, answer))
        self.addCleanup(lambda: setattr(journal, "note", was))
        headless = serve.Headless(Settings())
        headless.jarvis = FakeJarvis(reply="Opening Google.")
        headless.ask("open google")
        self.assertEqual(kept, [("open google", "Opening Google.")])

    def test_a_journal_that_falls_over_never_costs_you_the_answer(self):
        from core import journal

        was = journal.note

        def broken(*a, **k):
            raise OSError("disk full")
        journal.note = broken
        self.addCleanup(lambda: setattr(journal, "note", was))
        headless = serve.Headless(Settings())
        headless.jarvis = FakeJarvis(reply="Done, sir.")
        self.assertEqual(headless.ask("do the thing"), "Done, sir.")


class OneWindowTests(unittest.TestCase):
    """Summoning must raise the window that is there, never add a second one."""

    def setUp(self):
        self.headless = serve.Headless(Settings())

    def test_a_window_this_run_started_is_raised(self):
        raised, opened = [], []
        self.headless.viewer = type("P", (), {"pid": 4321, "poll": lambda self: None})()
        self.headless.front = lambda pid: raised.append(pid) or True
        self.headless.desk_open = lambda *a, **k: opened.append(1)
        self.headless.summon()
        self.assertEqual(raised, [4321])
        self.assertEqual(opened, [])

    def test_a_window_left_by_an_earlier_run_is_raised_too(self):
        """The engine restarts far more often than the window does."""
        raised, opened = [], []
        self.headless.viewer = None
        self.headless.viewer_pid = staticmethod(lambda: 999)
        self.headless.front = lambda pid: raised.append(pid) or True
        self.headless.desk_open = lambda *a, **k: opened.append(1)
        self.headless.summon()
        self.assertEqual(raised, [999])
        self.assertEqual(opened, [])

    def test_with_no_window_anywhere_one_is_opened(self):
        opened = []
        self.headless.viewer = None
        self.headless.viewer_pid = staticmethod(lambda: None)
        self.headless.desk_open = lambda *a, **k: opened.append(1)
        self.headless.summon()
        self.assertEqual(opened, [1])

    def test_a_window_that_refuses_to_come_forward_is_replaced(self):
        opened = []
        self.headless.viewer = None
        self.headless.viewer_pid = staticmethod(lambda: 999)
        self.headless.front = lambda pid: False
        self.headless.desk_open = lambda *a, **k: opened.append(1)
        self.headless.summon()
        self.assertEqual(opened, [1])

    def test_a_window_from_the_last_engine_is_replaced_not_raised(self):
        """Its secret died with that engine, so raising it only shows ENGINE AWAY for longer."""
        import signal

        killed, opened, raised = [], [], []
        self.headless.viewer_pid = staticmethod(lambda: 4242)
        self.headless.front = lambda pid: raised.append(pid) or True
        self.headless.desk_open = lambda *a, **k: opened.append(1)
        was = serve.os.kill
        serve.os.kill = lambda pid, sig: killed.append((pid, sig))
        try:
            self.headless.fresh_window()
        finally:
            serve.os.kill = was
        self.assertEqual(killed, [(4242, signal.SIGTERM)])
        self.assertEqual(opened, [1])
        self.assertEqual(raised, [])

    def test_with_no_window_anywhere_it_just_opens_one(self):
        opened = []
        self.headless.viewer_pid = staticmethod(lambda: None)
        self.headless.desk_open = lambda *a, **k: opened.append(1)
        self.headless.fresh_window()
        self.assertEqual(opened, [1])

    def test_a_window_that_is_already_gone_is_not_a_problem(self):
        opened = []
        self.headless.viewer_pid = staticmethod(lambda: 4242)
        self.headless.desk_open = lambda *a, **k: opened.append(1)
        was = serve.os.kill

        def gone(_pid, _sig):
            raise ProcessLookupError("already closed")
        serve.os.kill = gone
        try:
            self.headless.fresh_window()
        finally:
            serve.os.kill = was
        self.assertEqual(opened, [1])

    def test_it_never_reports_its_own_pid(self):
        self.assertNotEqual(self.headless.viewer_pid(), __import__("os").getpid())


class Listener:
    def __init__(self, spec, role, error=None):
        self.spec, self.role, self.error = spec, role, error


class ShortcutCheckTests(unittest.TestCase):
    """Registering a shortcut is not receiving one, so the check presses the keys for real."""

    def setUp(self):
        from core import oslayer

        self.oslayer = oslayer
        self.was = oslayer.key_press
        self.addCleanup(lambda: setattr(oslayer, "key_press", self.was))
        import window_manager.hotkey as hotkey

        was = hotkey.HotkeyListener.input_monitoring
        hotkey.HotkeyListener.input_monitoring = staticmethod(lambda: 0)
        self.addCleanup(lambda: setattr(hotkey.HotkeyListener, "input_monitoring", was))
        self.headless = serve.Headless(Settings())
        self.headless.may_press = staticmethod(lambda: True)
        self.pressed = []

    def press(self, arrives=True):
        def key_press(key, modifiers=()):
            self.pressed.append((key, tuple(modifiers)))
            if arrives:
                spec = "+".join(list(modifiers) + [key])
                self.headless.heard[spec] = self.headless.heard.get(spec, 0) + 1
            return True
        self.oslayer.key_press = key_press

    def test_a_shortcut_that_arrives_is_reported_as_heard(self):
        self.press(arrives=True)
        self.headless.listeners = [Listener("ctrl+shift+j", "summon")]
        out = self.headless.shortcut_check(wait=0.5)
        self.assertTrue(out["ok"])
        self.assertEqual(out["shortcuts"]["summon"],
                         {"keys": "ctrl+shift+j", "state": "heard"})
        self.assertEqual(self.pressed[0], ("j", ("ctrl", "shift")))

    def test_a_shortcut_that_never_arrives_is_a_failure(self):
        self.press(arrives=False)
        self.headless.listeners = [Listener("ctrl+shift+c", "interrupt")]
        out = self.headless.shortcut_check(wait=0.1)
        self.assertFalse(out["ok"])
        self.assertEqual(out["shortcuts"]["interrupt"]["state"], "pressed, never arrived")
        self.assertEqual(len(self.pressed), 2)      # and it was given a second chance

    def test_a_listener_that_never_started_says_why(self):
        self.press(arrives=True)
        self.headless.listeners = [Listener("ctrl+shift+r", "reset", error="no Input Monitoring")]
        out = self.headless.shortcut_check(wait=0.1)
        self.assertFalse(out["ok"])
        self.assertIn("no Input Monitoring", out["shortcuts"]["reset"]["state"])
        self.assertEqual(self.pressed, [])          # nothing to press it at

    def test_keys_that_cannot_be_pressed_are_not_called_broken(self):
        self.oslayer.key_press = lambda key, modifiers=(): False
        self.headless.listeners = [Listener("ctrl+shift+j", "summon")]
        out = self.headless.shortcut_check(wait=0.1)
        self.assertFalse(out["ok"])
        self.assertEqual(out["shortcuts"]["summon"]["state"], "couldn't press it to find out")

    def test_it_does_not_call_a_shortcut_broken_when_it_cannot_press_keys(self):
        """Listening is Input Monitoring; pressing is Accessibility. Missing the second must not
        make a working shortcut look broken."""
        self.press(arrives=False)
        self.headless.may_press = staticmethod(lambda: False)
        self.headless.listeners = [Listener("ctrl+shift+j", "summon")]
        out = self.headless.shortcut_check(wait=0.1)
        self.assertEqual(out["shortcuts"]["summon"]["state"],
                         "listening, but I can't press keys to check it")
        self.assertIn("Accessibility", out["note"])
        self.assertEqual(self.pressed, [])              # and it didn't waste a keystroke trying

    def test_a_listener_that_never_started_still_says_so_when_blind(self):
        self.headless.may_press = staticmethod(lambda: False)
        self.headless.listeners = [Listener("ctrl+shift+r", "reset", error="no Input Monitoring")]
        out = self.headless.shortcut_check(wait=0.1)
        self.assertIn("no Input Monitoring", out["shortcuts"]["reset"]["state"])

    def test_a_permission_taken_away_is_reported_before_the_next_restart(self):
        """The tap outlives the permission, so the failure would otherwise be days away."""
        import window_manager.hotkey as hotkey

        was = hotkey.HotkeyListener.input_monitoring
        hotkey.HotkeyListener.input_monitoring = staticmethod(lambda: 1)
        self.addCleanup(lambda: setattr(hotkey.HotkeyListener, "input_monitoring", was))
        self.press(arrives=True)
        self.headless.listeners = [Listener("ctrl+shift+j", "summon")]
        out = self.headless.shortcut_check(wait=0.2)
        self.assertFalse(out["ok"])
        self.assertIn("taken away", out["note"])

    def test_with_both_permissions_there_is_no_note(self):
        self.press(arrives=True)
        self.headless.may_press = staticmethod(lambda: True)
        self.headless.listeners = [Listener("ctrl+shift+j", "summon")]
        out = self.headless.shortcut_check(wait=0.5)
        self.assertTrue(out["ok"])
        self.assertNotIn("note", out)

    def test_every_shortcut_is_checked(self):
        self.press(arrives=True)
        self.headless.listeners = [Listener("ctrl+shift+j", "summon"),
                                   Listener("ctrl+shift+c", "interrupt"),
                                   Listener("ctrl+shift+r", "reset")]
        out = self.headless.shortcut_check(wait=0.5)
        self.assertEqual(sorted(out["shortcuts"]), ["interrupt", "reset", "summon"])
        self.assertTrue(out["ok"])


class ShortcutsFireTests(unittest.TestCase):
    """What a pressed key actually does, and that a broken action can't take the daemon down."""

    def setUp(self):
        self.headless = serve.Headless(Settings())

    def wire(self, error=None):
        """Stand in for the real listeners and hand back {keys: the callback they were given}."""
        held = {}

        class FakeListener:
            def __init__(self, spec, callback, hotkey_id=None, name=None):
                held[spec] = callback
                self.spec, self.error, self.ready = spec, error, _Ready()

            def start(self):
                pass

        import window_manager.hotkey as hotkey
        was = hotkey.HotkeyListener
        hotkey.HotkeyListener = FakeListener
        self.addCleanup(lambda: setattr(hotkey, "HotkeyListener", was))
        return held

    def test_pressing_a_shortcut_runs_it_and_is_counted(self):
        held = self.wire()
        done = []
        self.headless.summon = lambda: done.append("summon")
        self.headless.interrupt = lambda: None
        self.headless.forget = lambda: None
        self.headless.hotkeys()
        held["ctrl+shift+j"]()
        self.assertEqual(done, ["summon"])
        self.assertEqual(self.headless.heard["ctrl+shift+j"], 1)

    def test_the_ones_macos_refuses_come_back_as_failures(self):
        self.wire(error="no Input Monitoring")
        self.headless.summon = self.headless.interrupt = self.headless.forget = lambda: None
        failed = self.headless.hotkeys(retry=0.0)
        self.assertEqual([what for _, _, _, what in failed],
                         ["summon", "interrupt", "reset"])

    def test_a_refused_shortcut_is_still_listed_so_the_check_can_report_it(self):
        self.wire(error="no Input Monitoring")
        self.headless.summon = self.headless.interrupt = self.headless.forget = lambda: None
        self.headless.hotkeys(retry=0.0)
        self.assertEqual(len(self.headless.listeners), 3)
        self.assertTrue(all(listener.error for listener in self.headless.listeners))

    def test_trying_again_replaces_the_listener_rather_than_piling_up(self):
        """Switching Input Monitoring on should make the shortcuts work, not make six of them."""
        self.wire(error="no Input Monitoring")
        self.headless.summon = self.headless.interrupt = self.headless.forget = lambda: None
        failed = self.headless.hotkeys(retry=0.0)
        self.wire(error=None)
        again = self.headless.hotkeys(failed, retry=0.0)
        self.assertEqual(again, [])
        self.assertEqual(len(self.headless.listeners), 3)
        self.assertFalse(any(listener.error for listener in self.headless.listeners))

    def test_it_stops_asking_once_macos_says_yes(self):
        self.wire(error=None)
        self.headless.summon = lambda: None
        serve.STOP.clear()
        self.addCleanup(serve.STOP.clear)
        self.headless.keep_trying([("ctrl+shift+j", lambda: None, 1, "summon")], gap=0.01)
        self.assertEqual([listener.spec for listener in self.headless.listeners], ["ctrl+shift+j"])

    def test_it_gives_up_asking_when_jarvis_is_told_to_stop(self):
        self.wire(error="no Input Monitoring")
        self.headless.summon = lambda: None
        serve.STOP.set()
        self.addCleanup(serve.STOP.clear)
        self.headless.keep_trying([("ctrl+shift+j", lambda: None, 1, "summon")], gap=30)
        self.assertEqual(self.headless.listeners, [])       # it never even tried

    def test_an_action_that_throws_is_still_counted_and_does_not_escape(self):
        held = self.wire()

        def explode():
            raise RuntimeError("no window server")
        self.headless.summon = explode
        self.headless.interrupt = lambda: None
        self.headless.forget = lambda: None
        self.headless.hotkeys()
        held["ctrl+shift+j"]()                              # must not raise
        self.assertEqual(self.headless.heard["ctrl+shift+j"], 1)


class _Ready:
    def wait(self, _timeout=None):
        return True


if __name__ == "__main__":
    unittest.main()
