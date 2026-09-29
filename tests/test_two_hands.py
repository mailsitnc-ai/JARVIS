"""Two hands: pinching a picture bigger, and not doing it by accident."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.gestures import TwoHands  # noqa: E402


def hand(x, y=0.5, pinched=True, size=0.2):
    """21 landmarks for a hand at (x, y), holding something or not."""
    points = [(x, y)] * 21
    points[0] = (x, y + size)                      # wrist
    points[9] = (x, y)                             # middle knuckle: wrist -> here is the palm
    points[4] = (x, y)                             # thumb tip
    points[8] = (x, y) if pinched else (x + size * 0.9, y)   # index tip, near or far
    return points


class PinchingTests(unittest.TestCase):
    def test_a_hand_holding_something_and_one_not(self):
        self.assertTrue(TwoHands.pinched(hand(0.3)))
        self.assertFalse(TwoHands.pinched(hand(0.3, pinched=False)))


class ZoomTests(unittest.TestCase):
    """Distances here are in PALM WIDTHS, the unit the code thinks in: one step of zoom is
    TwoHands.STEP of them, however big your hands are or how far away you sit."""

    def setUp(self):
        self.both = TwoHands()

    def pair(self, span, size=0.2, pinched=True):
        apart = span * size                     # span is measured against the hands themselves
        return [hand(0.5 - apart / 2, pinched=pinched, size=size),
                hand(0.5 + apart / 2, pinched=pinched, size=size)]

    def test_one_hand_alone_does_nothing(self):
        self.assertEqual(self.both.update([hand(0.4)], 0.0), [])

    def test_hands_that_are_not_pinching_do_nothing(self):
        """You reached for your tea. That is not a zoom."""
        self.assertEqual(self.both.update(self.pair(1.0, pinched=False), 0.0), [])
        self.assertEqual(self.both.update(self.pair(3.0, pinched=False), 1.0), [])

    def test_the_first_moment_only_takes_a_measurement(self):
        self.assertEqual(self.both.update(self.pair(1.0), 0.0), [])

    def test_nothing_happens_until_the_hands_have_settled(self):
        """A quarter of a second, so a hand arriving mid-pinch doesn't fling the zoom."""
        self.both.update(self.pair(1.0), 0.0)
        self.assertEqual(self.both.update(self.pair(3.0), 0.1), [])

    def test_hands_moving_apart_zoom_in(self):
        self.both.update(self.pair(1.0), 0.0)
        self.assertEqual(self.both.update(self.pair(1.0 + TwoHands.STEP), 1.0), [("zoom", 1)])

    def test_hands_coming_together_zoom_out(self):
        self.both.update(self.pair(3.0), 0.0)
        self.assertEqual(self.both.update(self.pair(3.0 - TwoHands.STEP), 1.0), [("zoom", -1)])

    def test_a_small_wobble_is_not_a_zoom(self):
        self.both.update(self.pair(2.0), 0.0)
        self.assertEqual(self.both.update(self.pair(2.0 + TwoHands.STEP * 0.6), 1.0), [])
        self.assertEqual(self.both.update(self.pair(2.0 - TwoHands.STEP * 0.6), 1.1), [])

    def test_a_big_sweep_gives_several_steps_but_not_a_flood(self):
        self.both.update(self.pair(1.0), 0.0)
        out = self.both.update(self.pair(10.0), 1.0)
        self.assertEqual(out, [("zoom", 1)] * 3)     # capped: three at a time, not thirty

    def test_each_step_is_measured_from_the_last_one(self):
        """Otherwise a slow steady pull fires once and then never again."""
        self.both.update(self.pair(1.0), 0.0)
        steps = [self.both.update(self.pair(1.0 + TwoHands.STEP * n), 1.0 + n)
                 for n in (1, 2, 3)]
        self.assertEqual(steps, [[("zoom", 1)]] * 3)

    def test_letting_go_and_starting_again_re_measures(self):
        self.both.update(self.pair(1.0), 0.0)
        self.both.update(self.pair(1.0 + TwoHands.STEP), 1.0)
        self.both.update(self.pair(1.0, pinched=False), 2.0)          # let go
        self.assertEqual(self.both.update(self.pair(5.0), 3.0), [])   # a new grip: measure first
        self.assertEqual(self.both.update(self.pair(5.0 + TwoHands.STEP), 4.0), [("zoom", 1)])

    def test_the_same_gesture_near_and_far_from_the_camera(self):
        """A small hand far away must mean the same as a big one close up."""
        near, far = TwoHands(), TwoHands()
        for both, size in ((near, 0.25), (far, 0.08)):
            both.update(self.pair(1.0, size=size), 0.0)
            with self.subTest(size=size):
                self.assertEqual(both.update(self.pair(1.0 + TwoHands.STEP, size=size), 1.0),
                                 [("zoom", 1)])


if __name__ == "__main__":
    unittest.main()
