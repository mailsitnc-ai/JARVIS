"""The live picture: it runs only while there is work, and it keeps nothing when there isn't."""
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import livestream  # noqa: E402


class Fake:
    """Stands in for the screen. Counts how often it was asked and what it was asked to look under."""

    def __init__(self, answer=b"jpeg-bytes"):
        self.answer = answer
        self.taken = 0
        self.beneath = []

    def __call__(self, below=None):
        self.taken += 1
        self.beneath.append(below)
        return self.answer


class StreamTests(unittest.TestCase):
    def setUp(self):
        self.was = livestream.grab
        self.addCleanup(lambda: setattr(livestream, "grab", self.was))

    def stream(self, camera, **kwargs):
        livestream.grab = camera
        live = livestream.Stream(fps=40, idle=kwargs.pop("idle", 1.0), **kwargs)
        self.addCleanup(live.stop)
        return live

    def settle(self, test, limit=2.0):
        end = time.time() + limit
        while time.time() < end and not test():
            time.sleep(0.02)
        return test()

    def test_nothing_is_taken_until_there_is_work(self):
        camera = Fake()
        live = self.stream(camera)
        time.sleep(0.15)
        self.assertEqual(camera.taken, 0)
        self.assertFalse(live.running())
        self.assertIsNone(live.frame()[0])

    def test_work_starts_it_and_a_frame_arrives(self):
        camera = Fake()
        live = self.stream(camera)
        live.touch()
        self.assertTrue(self.settle(lambda: live.frame()[0] is not None))
        frame, stamp = live.frame()
        self.assertEqual(frame, b"jpeg-bytes")
        self.assertGreater(stamp, 0)

    def test_stopping_drops_the_last_frame(self):
        """Nothing to delete afterwards, because nothing outlives the work."""
        live = self.stream(Fake())
        live.touch()
        self.assertTrue(self.settle(lambda: live.frame()[0] is not None))
        live.stop()
        self.assertIsNone(live.frame()[0])
        self.assertEqual(live.frame()[1], 0.0)

    def test_it_stops_by_itself_once_nothing_is_happening(self):
        live = self.stream(Fake(), idle=0.2)
        live.touch()
        self.assertTrue(self.settle(lambda: live.running()))
        self.assertTrue(self.settle(lambda: not live.running(), limit=3.0))
        self.assertIsNone(live.frame()[0])

    def test_more_work_keeps_it_going(self):
        live = self.stream(Fake(), idle=0.3)
        live.touch()
        for _ in range(4):
            time.sleep(0.12)
            live.touch()
        self.assertTrue(live.running())

    def test_it_looks_beneath_the_window_it_is_told_about(self):
        camera = Fake()
        live = self.stream(camera, below=lambda: 4242)
        live.touch()
        self.assertTrue(self.settle(lambda: camera.taken > 0))
        self.assertEqual(camera.beneath[0], 4242)

    def test_a_window_it_cannot_find_is_not_fatal(self):
        camera = Fake()

        def blow_up():
            raise RuntimeError("no window server")
        live = self.stream(camera, below=blow_up)
        live.touch()
        self.assertTrue(self.settle(lambda: camera.taken > 0))
        self.assertIsNone(camera.beneath[0])

    def test_a_camera_that_gives_nothing_says_so_and_keeps_going(self):
        live = self.stream(Fake(answer=None))
        live.touch()
        self.assertTrue(self.settle(lambda: bool(live.trouble)))
        self.assertTrue(live.running())
        self.assertIsNone(live.frame()[0])

    def test_trouble_clears_when_the_picture_comes_back(self):
        camera = Fake(answer=None)
        live = self.stream(camera)
        live.touch()
        self.assertTrue(self.settle(lambda: bool(live.trouble)))
        camera.answer = b"jpeg-bytes"
        self.assertTrue(self.settle(lambda: live.trouble == ""))

    def test_settling_lets_it_run_on_and_then_stop(self):
        """A task is over before what it asked for has happened - the picture outlasts it a little."""
        live = self.stream(Fake(), idle=5.0)
        live.touch()
        self.assertTrue(self.settle(lambda: live.running()))
        live.settle(0.3)
        self.assertTrue(live.running())                       # still there, just after the task
        self.assertTrue(self.settle(lambda: not live.running(), limit=3.0))
        self.assertIsNone(live.frame()[0])

    def test_settling_something_that_is_not_running_starts_nothing(self):
        camera = Fake()
        live = self.stream(camera)
        live.settle(2.0)
        time.sleep(0.2)
        self.assertFalse(live.running())
        self.assertEqual(camera.taken, 0)

    def test_starting_twice_does_not_make_two_of_it(self):
        live = self.stream(Fake())
        live.touch()
        self.assertTrue(self.settle(lambda: live.running()))
        first = live._thread
        live.touch()
        live.start()
        self.assertIs(live._thread, first)


class TellingTheWindowTests(unittest.TestCase):
    """The window is raised while there is a picture, and dropped when there isn't."""

    def setUp(self):
        self.was = livestream.grab
        self.addCleanup(lambda: setattr(livestream, "grab", self.was))
        livestream.grab = Fake()
        self.said = []

    def test_it_says_when_it_starts_and_when_it_ends(self):
        live = livestream.Stream(fps=40, idle=0.2,
                                 on_change=lambda on, why="": self.said.append((on, why)))
        self.addCleanup(live.stop)
        live.touch()
        end = time.time() + 3.0
        while time.time() < end and not (self.said and self.said[-1][0] is False):
            time.sleep(0.02)
        self.assertEqual(self.said, [(True, ""), (False, "done")])

    def test_it_says_when_it_was_cut_short_rather_than_finished(self):
        """Hand control takes the screen away; the window must not grab it back."""
        live = livestream.Stream(fps=40, idle=5.0,
                                 on_change=lambda on, why="": self.said.append((on, why)))
        self.addCleanup(live.stop)
        live.touch()
        end = time.time() + 2.0
        while time.time() < end and not self.said:
            time.sleep(0.02)
        live.stop()
        end = time.time() + 2.0
        while time.time() < end and len(self.said) < 2:
            time.sleep(0.02)
        self.assertEqual(self.said[-1], (False, "cut"))

    def test_a_listener_that_throws_does_not_stop_the_picture(self):
        def cross(_on, _why=""):
            raise RuntimeError("no window")
        live = livestream.Stream(fps=40, idle=1.0, on_change=cross)
        self.addCleanup(live.stop)
        live.touch()
        end = time.time() + 2.0
        while time.time() < end and live.frame()[0] is None:
            time.sleep(0.02)
        self.assertIsNotNone(live.frame()[0])


class LookingAtTheRealScreenTests(unittest.TestCase):
    """The parts that only mean anything on a Mac."""

    def test_permission_is_a_yes_no_or_not_applicable(self):
        self.assertIn(livestream.allowed(), (True, False, None))

    def test_no_window_belongs_to_a_process_that_is_not_there(self):
        self.assertIsNone(livestream.window_of(0x7FFFFFFF))

    def test_a_frame_is_jpeg_and_is_handed_over_not_stored(self):
        if sys.platform != "darwin":
            self.skipTest("macOS only")
        frame = livestream.grab()
        if frame is None:
            self.skipTest("this machine won't give us a picture")
        self.assertTrue(frame.startswith(b"\xff\xd8"))      # JPEG, in memory, not a path
        self.assertGreater(len(frame), 500)


if __name__ == "__main__":
    unittest.main()
