"""The panel and the corner reactor taking turns, and the greeting that decides which startup plays.

Neither needs a screen. The window events are a list you append callables to, so a fake window with
three lists tests the whole rule - which is the point of pulling the wiring out of open_window: the
behaviour is "exactly one of the two is ever on screen", and that is a statement about logic, not
about Cocoa.
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tests.helpers import IsolatedCase  # noqa: E402

from core import waking  # noqa: E402
from ui import desk  # noqa: E402


class Hook(list):
    """pywebview's event slot: += a callable, and it is called when the event fires."""

    def __iadd__(self, fn):
        self.append(fn)
        return self

    def fire(self):
        return [fn() for fn in self]


class FakeWindow:
    def __init__(self, hide_raises=False):
        self.events = type("E", (), {})()
        self.events.closing = Hook()
        self.events.minimized = Hook()
        self.events.restored = Hook()
        self.events.shown = Hook()
        self.hidden = False          # pywebview hide(): the window is gone from the screen
        self.minimised = False       # ... and this is the dock, which is a different thing
        self.hide_raises = hide_raises

    @property
    def on_screen(self):
        return not self.hidden and not self.minimised

    def hide(self):
        if self.hide_raises:
            raise RuntimeError("no window server")
        self.hidden = True

    def show(self):
        self.hidden = self.minimised = False

    def restore(self):
        self.hidden = self.minimised = False


class FakeCorner:
    def __init__(self):
        self.showing = False
        self.on_quit = lambda: None

    def show(self):
        self.showing = True

    def hide(self):
        self.showing = False


class TakingTurns(IsolatedCase):
    def setUp(self):
        super().setUp()
        self.window, self.corner = FakeWindow(), FakeCorner()
        self.wired = desk.wire_the_corner(self.window, self.corner)

    def test_minimising_the_panel_brings_the_corner_up(self):
        self.window.events.minimized.fire()
        self.assertTrue(self.corner.showing)

    def test_restoring_it_takes_the_corner_away(self):
        self.window.events.minimized.fire()
        self.window.events.restored.fire()
        self.assertFalse(self.corner.showing)

    def test_being_shown_counts_as_coming_back(self):
        """A window that is un-hidden does not always report a restore, and two reactors is one too many."""
        self.window.events.minimized.fire()
        self.window.events.shown.fire()
        self.assertFalse(self.corner.showing)

    def test_closing_puts_it_away_rather_than_ending_it(self):
        kept_open = self.window.events.closing.fire()
        self.assertEqual(kept_open, [False], "False cancels the close")
        self.assertTrue(self.window.hidden)
        self.assertTrue(self.corner.showing)

    def test_the_corners_quit_really_does_close_it(self):
        self.corner.on_quit()
        self.assertEqual(self.window.events.closing.fire(), [True])

    def test_a_window_that_cannot_hide_is_allowed_to_close(self):
        """Better a panel that closes than one with no way out of it."""
        window, corner = FakeWindow(hide_raises=True), FakeCorner()
        desk.wire_the_corner(window, corner)
        self.assertEqual(window.events.closing.fire(), [True])

    def happens(self, what):
        """Put the panel where the event says it already is, then tell the handlers about it.

        The events are notifications, not commands - macOS has already minimised the window by the
        time `minimized` fires - so the fake has to move first or the test is modelling nothing.
        """
        if what == "minimised":
            self.window.minimised = True
        elif what in ("restored", "shown"):
            self.window.minimised = self.window.hidden = False
        getattr(self.window.events, {"minimised": "minimized", "restored": "restored",
                                     "shown": "shown", "closed": "closing"}[what]).fire()

    def test_they_never_both_end_up_on_screen(self):
        """The rule the whole thing exists to keep, through every order these can arrive in."""
        for what in ("minimised", "restored", "shown", "minimised", "closed", "shown",
                     "closed", "minimised", "restored", "closed"):
            self.happens(what)
            self.assertFalse(self.window.on_screen and self.corner.showing,
                             f"both were up after {what}")
            self.assertTrue(self.window.on_screen or self.corner.showing,
                            f"neither was up after {what} - there would be no way back")


class WhichStartupPlays(IsolatedCase):
    def test_a_fresh_install_is_not_a_waking(self):
        """There is no previous mark to be far from, and "welcome back" would be a small lie."""
        self.assertFalse(waking.beat(now=1_000_000.0))
        self.assertFalse(waking.pending())

    def test_a_long_gap_means_the_machine_was_away(self):
        waking.beat(now=1_000_000.0)
        self.assertTrue(waking.beat(now=1_000_000.0 + waking.SLEPT + 60))
        self.assertTrue(waking.pending())

    def test_an_ordinary_gap_does_not(self):
        waking.beat(now=1_000_000.0)
        self.assertFalse(waking.beat(now=1_000_000.0 + waking.BEAT))
        self.assertFalse(waking.pending())

    def test_the_long_greeting_is_owed_once(self):
        waking.beat(now=1_000_000.0)
        waking.beat(now=1_000_000.0 + waking.SLEPT + 60)
        self.assertEqual(waking.greeting(), waking.FULL)
        self.assertEqual(waking.greeting(), waking.SHORT, "closing and reopening gets the short one")
        self.assertEqual(waking.greeting(), waking.SHORT)

    def test_jarvis_starting_owes_the_long_one(self):
        """Quitting it and starting it again is the thing that most feels like a fresh start.

        The sleep rule could never catch it: a relaunch takes twenty seconds and the rule needs seven
        minutes, so force-quitting JARVIS produced the SHORTEST possible greeting.
        """
        waking.beat(now=1_000_000.0)
        self.assertFalse(waking.pending())
        waking.started(now=1_000_020.0)
        self.assertTrue(waking.pending())
        self.assertEqual(waking.greeting(), waking.FULL)
        self.assertEqual(waking.greeting(), waking.SHORT)

    def test_starting_does_not_wipe_what_was_already_known(self):
        waking.beat(now=1_000_000.0)
        waking.started(now=1_000_020.0)
        self.assertEqual(waking.greeting(), waking.FULL)
        # the mark moved forward, so the next beat is measured from the restart, not from before it
        self.assertFalse(waking.beat(now=1_000_040.0))

    def test_the_mark_survives_a_broken_file(self):
        waking.path().parent.mkdir(parents=True, exist_ok=True)
        waking.path().write_text("{not json", encoding="utf-8")
        self.assertFalse(waking.beat(now=1_000_000.0))
        self.assertEqual(waking.greeting(), waking.SHORT)


if __name__ == "__main__":
    unittest.main()
