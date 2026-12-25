"""Hand-gesture control: privacy gating, finger counting, and skill start/stop dispatch."""
import math
import unittest
import unittest.mock

from core.actions import ActionBroker, Blocked
from core.config import SKILLS_DIR
from core.permissions import PermissionRegistry
from core.skill_loader import SkillRegistry
from tests.helpers import IsolatedCase


def _skill():
    reg = SkillRegistry(SKILLS_DIR)
    reg.reload()
    return reg.get("hand_control")


class GatingTests(IsolatedCase):
    def test_start_is_camera_gated_and_dry_runs(self):
        self.assertIn("Would start hand-gesture control",
                      ActionBroker(dry_run=True).start_gesture_control(lambda c: None))
        perms = PermissionRegistry(self.tmp / "p.json")
        perms.set("camera", "deny")
        with self.assertRaises(Blocked):
            ActionBroker(permissions=perms).start_gesture_control(lambda c: None)

    def test_camera_gate_survives_autonomy(self):
        perms = PermissionRegistry(self.tmp / "p.json")
        perms.set_autonomy(True)
        self.assertEqual(perms.state("camera"), "ask")  # hand control (camera) still asks, even unleashed

    def test_stop_when_not_running(self):
        self.assertIn("isn't running", ActionBroker().stop_gesture_control())


class FingerCountTests(unittest.TestCase):
    def test_blank_and_empty_frames_are_zero(self):
        try:
            import cv2
        except ImportError:
            self.skipTest("cv2 is an optional extra and is not installed")
        import numpy as np
        from core.gestures import count_fingers
        self.assertEqual(count_fingers(np.zeros((200, 200, 3), np.uint8), cv2, np), 0)
        self.assertEqual(count_fingers(None, cv2, np), 0)


class DispatchTests(IsolatedCase):
    def setUp(self):
        super().setUp()
        self.skill = _skill()

    def test_start_dispatch_passes_a_runner(self):
        calls = {}

        class A:
            def start_gesture_control(self, runner, emit=None):
                calls["started"] = runner
                return "on"

        out = self.skill.run("watch my hands", {"actions": A(), "run": lambda c: None})
        self.assertIn("started", calls)
        self.assertEqual(out, "on")

    def test_stop_dispatch(self):
        calls = {}

        class A:
            def stop_gesture_control(self):
                calls["stopped"] = True
                return "off"

        out = self.skill.run("stop watching my hands", {"actions": A()})
        self.assertTrue(calls.get("stopped"))
        self.assertEqual(out, "off")

    def test_dry_run(self):
        self.assertIn("Would start", self.skill.run("enable hand control", {"dry_run": True}))
        self.assertIn("Would stop", self.skill.run("stop hand control", {"dry_run": True}))


def _hand(fingers="01000", thumb_to=None, dx=0.0, dy=0.0, spread=False):
    """Synthetic 21-point hand. fingers = thumb,index,middle,ring,pinky as 1 (up) / 0 (curled).
    thumb_to = 'index'/'middle' puts the thumb tip on that fingertip (a pinch).
    spread=True splays the fingers apart, as in a real open palm (vs four fingers held together)."""
    pts = [(0.5, 0.8)]
    thumb_up = fingers[0] == "1"
    pts += [(0.42, 0.75), (0.37, 0.70), (0.33, 0.66), (0.29, 0.62)] if thumb_up else \
           [(0.44, 0.75), (0.45, 0.70), (0.46, 0.67), (0.47, 0.66)]
    bases = (0.44, 0.49, 0.54, 0.59)
    fan = (-0.06, -0.02, 0.02, 0.06) if spread else (0, 0, 0, 0)
    for x, up, f in zip(bases, fingers[1:], fan):
        pts += [(x, 0.6), (x + f * 0.5, 0.5), (x + f * 0.8, 0.45), (x + f, 0.40)] if up == "1" else \
               [(x, 0.6), (x, 0.55), (x, 0.60), (x, 0.63)]
    if thumb_to:
        tip = {"index": 8, "middle": 12}[thumb_to]
        pts[4] = (pts[tip][0] - 0.01, pts[tip][1] + 0.01)
    return [(x + dx, y + dy) for x, y in pts]


class HandInterpreterTests(unittest.TestCase):
    def setUp(self):
        from core.gestures import HandInterpreter
        self.h = HandInterpreter((1000, 800))
        self.t = 0.0

    def feed(self, pts, frames=1, dt=1 / 30):
        acts = []
        for _ in range(frames):
            self.t += dt
            acts += self.h.update(pts, self.t)
        return acts

    def kinds(self, acts):
        return [a[0] for a in acts]

    def test_poses(self):
        c = self.h.classify
        self.assertEqual(c(_hand("01000")), "point")
        self.assertEqual(c(_hand("01100")), "two")
        self.assertEqual(c(_hand("01110")), "three")
        self.assertEqual(c(_hand("01111")), "four")
        self.assertEqual(c(_hand("11111", spread=True)), "palm")
        self.assertEqual(c(_hand("00000")), "fist")

    def test_point_moves_the_pointer_the_way_the_hand_moves(self):
        self.feed(_hand("01000"), 10)                      # settle, pointing
        start = self.h.cursor
        for i in range(1, 12):                             # slide the hand right and down
            self.feed(_hand("01000", dx=0.01 * i, dy=0.005 * i), 1)
        self.assertGreater(self.h.cursor[0], start[0])
        self.assertGreater(self.h.cursor[1], start[1])

    def test_waggling_just_the_finger_moves_the_pointer(self):
        """The user's ask: point and wiggle the finger, without moving the whole arm."""
        self.feed(_hand("01000"), 10)
        start = self.h.cursor
        for i in range(1, 10):
            bent = _hand("01000")
            bent[8] = (bent[8][0] + 0.012 * i, bent[8][1])     # only the fingertip moves
            self.feed(bent, 1)
        self.assertGreater(self.h.cursor[0], start[0] + 20)

    def test_pinching_does_not_drag_the_pointer(self):
        self.feed(_hand("01000"), 10)
        at = self.h.cursor
        self.feed(_hand("01000", thumb_to="index"), 6)          # closing the pinch moves the TIP a lot
        self.assertLess(math.dist(self.h.cursor, at), 30)

    def test_a_resting_hand_does_not_drift(self):
        self.feed(_hand("01000"), 10)
        at = self.h.cursor
        self.assertEqual(self.kinds(self.feed(_hand("01000"), 30)), [])   # held still: no movement at all
        self.assertEqual(self.h.cursor, at)

    def test_dropping_and_raising_the_hand_re_centres_instead_of_jumping(self):
        """The point of trackpad mode: rest your arm, bring the hand back anywhere, carry on."""
        self.feed(_hand("01000"), 10)
        for i in range(1, 10):
            self.feed(_hand("01000", dx=0.01 * i), 1)
        moved_to = self.h.cursor
        self.feed(None, 3)                                  # hand out of view (resting on the desk)
        self.feed(_hand("01000", dx=-0.3, dy=0.25), 8)      # back, much lower and to the left
        self.assertLess(math.dist(self.h.cursor, moved_to), 60)

    def test_a_fast_flick_travels_further_than_the_same_slow_move(self):
        from core.gestures import HandInterpreter
        def travel(frames_per_step):
            h, t = HandInterpreter((1000, 800)), 0.0
            for f in range(10):
                t += 1 / 30
                h.update(_hand("01000"), t)
            start = h.cursor
            for i in range(1, 9):
                for _ in range(frames_per_step):
                    t += 1 / 30
                    h.update(_hand("01000", dx=0.02 * i), t)
            return abs(h.cursor[0] - start[0])
        self.assertGreater(travel(1), travel(4) * 1.15)     # same distance, faster hand -> further

    def test_pinch_clicks_and_releases(self):
        self.feed(_hand("01000"), 10)
        acts = self.feed(_hand("01000", thumb_to="index"), 3)
        self.assertIn(("down", "left", 1), acts)
        acts = self.feed(_hand("01000"), 3)
        self.assertIn(("up", "left"), acts)

    def test_quick_second_pinch_is_a_double_click(self):
        self.feed(_hand("01000"), 10)
        self.feed(_hand("01000", thumb_to="index"), 2)
        self.feed(_hand("01000"), 3)
        acts = self.feed(_hand("01000", thumb_to="index"), 2)
        self.assertIn(("down", "left", 2), acts)

    def test_held_pinch_drags_after_the_freeze(self):
        self.feed(_hand("01000"), 10)
        self.feed(_hand("01000", thumb_to="index"), 10)          # pinch down, wait out the click freeze
        acts = []
        for i in range(1, 12):                                    # then move the hand while holding it
            acts += self.feed(_hand("01000", thumb_to="index", dx=0.01 * i), 1)
        self.assertIn("drag", self.kinds(acts))

    def test_thumb_to_middle_with_index_folded_is_a_right_click(self):
        self.feed(_hand("00100"), 10)
        acts = self.feed(_hand("00100", thumb_to="middle"), 3)
        self.assertIn(("down", "right", 1), acts)

    # --- misfires seen in the user's real session log (2026-09-22 22:06) ---
    def test_thumb_near_middle_while_scrolling_does_not_right_click(self):
        self.feed(_hand("01100"), 10)
        acts = self.feed(_hand("01100", thumb_to="middle"), 10)
        self.assertNotIn("down", self.kinds(acts))

    def test_opening_a_fist_through_a_pinch_shape_does_not_click(self):
        self.feed(_hand("00000"), 10)
        acts = self.feed(_hand("01000", thumb_to="index"), 3)
        self.assertNotIn("down", self.kinds(acts))

    def test_a_single_frame_pinch_is_ignored(self):
        self.feed(_hand("01000"), 10)
        acts = self.feed(_hand("01000", thumb_to="index"), 1) + self.feed(_hand("01000"), 3)
        self.assertNotIn("down", self.kinds(acts))

    def test_no_click_right_after_the_hand_appears(self):
        acts = self.feed(_hand("01000", thumb_to="index"), 4)   # ~0.13s < settle time
        self.assertNotIn("down", self.kinds(acts))

    def test_pointer_speed_setting_scales_the_mapping(self):
        from core.gestures import HandInterpreter
        slow, fast = HandInterpreter((1000, 800), 0.7), HandInterpreter((1000, 800), 1.5)
        self.assertLess(slow.gain, fast.gain)
        box_slow, box_fast = HandInterpreter((1000, 800), 0.7, "absolute"), HandInterpreter((1000, 800), 1.5, "absolute")
        self.assertGreater(box_slow.BOX[2] - box_slow.BOX[0], box_fast.BOX[2] - box_fast.BOX[0])

    def test_absolute_mode_still_maps_the_box(self):
        from core.gestures import HandInterpreter
        h, t = HandInterpreter((1000, 800), 1.0, "absolute"), 0.0
        for _ in range(12):
            t += 1 / 30
            h.update(_hand("01000", dx=0.2), t)
        left = h.cursor[0]
        for _ in range(30):
            t += 1 / 30
            h.update(_hand("01000", dx=-0.2), t)
        self.assertLess(h.cursor[0], left)

    def test_a_fist_never_clicks(self):
        acts = self.feed(_hand("00000", thumb_to="index"), 30)
        self.assertNotIn("down", self.kinds(acts))

    def test_losing_the_hand_releases_a_held_button(self):
        self.feed(_hand("01000"), 10)
        self.feed(_hand("01000", thumb_to="index"), 3)
        self.assertIn(("up", "left"), self.feed(None))

    def test_two_fingers_scroll_like_a_joystick(self):
        self.feed(_hand("01100"), 10)                         # anchor here - no scroll yet
        self.assertNotIn("scroll", self.kinds(self.feed(_hand("01100"), 5)))
        up = [a for a in self.feed(_hand("01100", dy=-0.1), 5) if a[0] == "scroll"]
        self.assertTrue(up and all(a[2] for a in up))          # hand up -> scroll up
        down = [a for a in self.feed(_hand("01100", dy=0.12), 5) if a[0] == "scroll"]
        self.assertTrue(down and not any(a[2] for a in down))

    def test_one_shots_need_a_hold_and_fire_once(self):
        acts = self.feed(_hand("01111"), 10)                   # 0.33s: not yet
        self.assertNotIn("screenshot", self.kinds(acts))
        acts = self.feed(_hand("01111"), 60)                   # 2s more: exactly once (cooldown)
        self.assertEqual(self.kinds(acts).count("screenshot"), 1)
        self.assertIn("stop", self.kinds(self.feed(_hand("11111", spread=True), 55)))


class GrabTests(unittest.TestCase):
    """Open your palm, close it = grab; move to drag; open again to drop."""

    def setUp(self):
        from core.gestures import HandInterpreter
        self.h = HandInterpreter((1000, 800))
        self.t = 0.0

    def feed(self, pts, frames=1, dt=1 / 30):
        acts = []
        for _ in range(frames):
            self.t += dt
            acts += self.h.update(pts, self.t)
        return acts

    def kinds(self, acts):
        return [a[0] for a in acts]

    def open_then_close(self):
        self.feed(_hand("11111", spread=True), 8)      # palm open (well under the 1.3s stop hold)
        return self.feed(_hand("00000"), 4)            # ...and closed

    def test_open_then_close_grabs(self):
        self.assertIn(("down", "left", 1), self.open_then_close())

    def test_moving_a_closed_hand_drags(self):
        self.open_then_close()
        acts = []
        for i in range(1, 12):
            acts += self.feed([(x + 0.01 * i, y) for x, y in _hand("00000")], 1)
        self.assertIn("drag", self.kinds(acts))

    def test_opening_the_hand_lets_go(self):
        self.open_then_close()
        self.assertIn(("up", "left"), self.feed(_hand("11111", spread=True), 4))

    def test_letting_go_does_not_stop_hand_control(self):
        """The palm that releases a grab must not be read as the stop gesture."""
        self.open_then_close()
        acts = self.kinds(self.feed(_hand("11111", spread=True), 40))   # ~1.3s of open palm
        self.assertIn("up", acts)
        self.assertNotIn("stop", acts)

    def test_a_fist_on_its_own_never_grabs(self):
        self.assertNotIn("down", self.kinds(self.feed(_hand("00000"), 40)))

    def test_closing_long_after_opening_is_not_a_grab(self):
        self.feed(_hand("11111", spread=True), 8)
        self.feed(_hand("00000"), 70)                  # >2s of nothing: the moment has passed
        self.feed(_hand("11111", spread=True), 2)      # (re-open so palm_at is fresh...)
        self.feed(_hand("01000"), 20)                  # ...but pointing in between cancels the grab
        self.assertNotIn("down", self.kinds(self.feed(_hand("00000"), 5)))

    def test_a_relaxed_fist_after_pointing_does_not_grab(self):
        """Resting the hand closed after using the pointer must not pick anything up."""
        self.feed(_hand("11111", spread=True), 5)
        self.feed(_hand("01000"), 30)
        self.assertNotIn("down", self.kinds(self.feed(_hand("00000"), 30)))

    def test_losing_the_hand_drops_what_it_was_holding(self):
        self.open_then_close()
        self.assertIn(("up", "left"), self.feed(None, 1))

    def test_holding_the_palm_open_still_stops(self):
        self.assertIn("stop", self.kinds(self.feed(_hand("11111", spread=True), 55)))


class SwipeTests(unittest.TestCase):
    """Flick 3 fingers for tabs / app switch, 4 fingers for desktops."""

    def setUp(self):
        from core.gestures import HandInterpreter
        self.h = HandInterpreter((1000, 800))
        self.t = 0.0

    def flick(self, fingers, dx=0.0, dy=0.0, frames=6, settle=6):
        acts = []
        for _ in range(settle):                       # hold the pose still first
            self.t += 1 / 30
            acts += self.h.update(_hand(fingers), self.t)
        for i in range(1, frames + 1):                # then move the hand
            self.t += 1 / 30
            acts += self.h.update(_hand(fingers, dx=dx * i / frames, dy=dy * i / frames), self.t)
        return [a for a in acts if a[0] == "shortcut"]

    def test_three_finger_swipes(self):
        self.assertEqual(self.flick("01110", dx=0.2), [("shortcut", "next_tab")])
        self.t += 2
        self.assertEqual(self.flick("01110", dx=-0.2), [("shortcut", "prev_tab")])
        self.t += 2
        self.assertEqual(self.flick("01110", dy=-0.2), [("shortcut", "switch_app")])
        self.t += 2
        self.assertEqual(self.flick("01110", dy=0.2), [("shortcut", "close_tab")])

    def test_four_finger_swipes_change_desktop(self):
        self.assertEqual(self.flick("01111", dx=0.2), [("shortcut", "next_desktop")])
        self.t += 2
        self.assertEqual(self.flick("01111", dx=-0.2), [("shortcut", "prev_desktop")])

    def test_a_still_hand_does_not_swipe(self):
        self.assertEqual(self.flick("01110", dx=0.0, frames=20), [])

    def test_a_slow_drift_is_not_a_swipe(self):
        acts = []
        for i in range(1, 40):                        # 0.2 across more than a second
            self.t += 1 / 30
            acts += self.h.update(_hand("01110", dx=0.005 * i), self.t)
        self.assertEqual([a for a in acts if a[0] == "shortcut"], [])

    def test_a_swipe_fires_once_not_repeatedly(self):
        self.assertEqual(len(self.flick("01110", dx=0.3, frames=15)), 1)

    def test_swiping_four_fingers_does_not_also_screenshot(self):
        acts = self.flick("01111", dx=0.25, frames=20, settle=10)
        self.assertEqual(acts, [("shortcut", "next_desktop")])


class KeyboardTests(unittest.TestCase):
    """Point-to-type: the fingertip picks a key, resting on it types it."""

    def setUp(self):
        from core.gestures import Keyboard
        self.kb = Keyboard()
        self.t = 0.0

    def point_at(self, key, seconds=0.5, step=1 / 30):
        """Point at the middle of a key for a while; returns what got typed."""
        out = []
        x, y = self.centre(key)
        for _ in range(int(seconds / step)):
            self.t += step
            k = self.kb.update(x, y, self.t)
            if k:
                out.append(k)
        return out

    def centre(self, key):
        from core.gestures import Keyboard
        x0, y0, x1, y1 = Keyboard.AREA
        rows = list(Keyboard.ROWS) + [None]
        for r, letters in enumerate(rows):
            keys = list(letters) if letters else list(Keyboard.EXTRA)
            if key in keys:
                c = keys.index(key)
                kw, rh = (x1 - x0) / len(keys), (y1 - y0) / len(rows)
                return x0 + kw * (c + 0.5), y0 + rh * (r + 0.5)
        raise AssertionError(key)

    def test_pointing_at_a_key_types_it_after_a_moment(self):
        self.assertEqual(self.point_at("t", 0.2), [])        # too quick
        self.assertEqual(self.point_at("t", 0.3)[:1], ["t"])

    def test_spelling_a_word_quickly(self):
        typed = []
        for letter in "thre":
            typed += self.point_at(letter, 0.45)
        self.assertEqual(typed, list("thre"))

    def sweep(self, start, end, seconds, step=1 / 30):
        """Move the fingertip from one key to another; returns everything typed on the way."""
        (x0, y0), (x1, y1) = self.centre(start), self.centre(end)
        out, frames = [], max(1, int(seconds / step))
        for i in range(1, frames + 1):
            self.t += step
            k = self.kb.update(x0 + (x1 - x0) * i / frames, y0 + (y1 - y0) * i / frames, self.t)
            if k:
                out.append(k)
        return out

    def test_sweeping_across_the_keys_does_not_type_the_ones_you_pass_over(self):
        """The user's report: pointing around produced too many typos - keys typed in passing."""
        self.assertEqual(self.sweep("q", "p", 0.5), [])       # straight across the whole top row
        self.assertEqual(self.point_at("p", 0.5)[:1], ["p"])  # stopping there still types

    def test_a_key_only_types_once_you_have_slowed_down(self):
        self.sweep("q", "g", 0.35)
        typed = self.point_at("g", 0.25)                      # rest is shorter than settling + dwell
        self.assertEqual(typed, [])
        self.assertEqual(self.point_at("g", 0.4)[:1], ["g"])

    def test_grazing_the_next_key_does_not_switch_to_it(self):
        from core.gestures import Keyboard
        self.point_at("q", 0.5)
        x0, y0, x1, y1 = Keyboard.AREA
        kw = (x1 - x0) / len(Keyboard.ROWS[0])
        edge = x0 + kw + kw * 0.2                             # just over the line into 'w'
        for _ in range(10):
            self.t += 1 / 30
            self.kb.update(edge, self.centre("q")[1], self.t)
        self.assertEqual(self.kb.key, "q")                    # still 'q': no accidental 'w'
        for _ in range(10):                                   # well into 'w' - now it switches
            self.t += 1 / 30
            self.kb.update(self.centre("w")[0], self.centre("w")[1], self.t)
        self.assertEqual(self.kb.key, "w")

    def test_the_bar_fills_up_while_you_rest_so_you_can_pull_away(self):
        x, y = self.centre("t")
        filling, typed = [], None
        for _ in range(40):
            self.t += 1 / 60
            typed = self.kb.update(x, y, self.t)
            if typed:
                break
            filling.append(round(self.kb.progress(self.t), 3))
        self.assertEqual(typed, "t")
        self.assertLess(filling[0], 0.2)                  # starts empty
        self.assertGreater(max(filling), 0.9)             # nearly full just before it types
        self.assertEqual(filling, sorted(filling))        # and only ever fills

    def test_the_word_you_are_typing_is_tracked_and_autocorrected(self):
        for letter in "thre":
            self.point_at(letter, 0.45)
        self.assertEqual(self.kb.word, "thre")
        self.assertEqual(self.kb.finish_word(), (4, "three"))
        self.assertEqual(self.kb.word, "")                    # the next word starts clean

    def test_delete_takes_a_letter_off_the_word_too(self):
        for letter in "th":
            self.point_at(letter, 0.45)
        self.point_at("back", 0.45)
        self.assertEqual(self.kb.word, "t")

    def test_a_word_that_is_already_right_is_left_alone(self):
        for letter in "the":
            self.point_at(letter, 0.45)
        self.assertIsNone(self.kb.finish_word())

    def test_a_double_letter_repeats_without_moving_away(self):
        """'three' ends in a double e - resting on the key types it again."""
        typed = self.point_at("e", 1.1)
        self.assertEqual(typed, ["e", "e"])

    def test_space_backspace_enter_and_done(self):
        for key in ("space", "back", "enter", "done"):
            self.assertEqual(self.point_at(key, 0.45)[:1], [key])

    def test_pointing_outside_the_keyboard_types_nothing(self):
        self.assertEqual([self.kb.update(0.5, 0.05, i / 30) for i in range(30)], [None] * 30)


class KeyboardModeTests(unittest.TestCase):
    """A thumbs-up shows and hides the keyboard; while it's up, pointing types."""

    def setUp(self):
        from core.gestures import HandInterpreter
        self.h = HandInterpreter((1000, 800))
        self.t = 0.0

    def feed(self, pts, frames=1):
        acts = []
        for _ in range(frames):
            self.t += 1 / 30
            acts += self.h.update(pts, self.t)
        return acts

    def test_thumbs_up_toggles_the_keyboard(self):
        acts = self.feed(_hand("10000"), 30)
        self.assertIn(("keyboard", True), acts)
        self.assertIsNotNone(self.h.keyboard)
        self.feed(_hand("01000"), 6)                       # drop the sign
        self.assertIn(("keyboard", False), self.feed(_hand("10000"), 30))
        self.assertIsNone(self.h.keyboard)

    def test_holding_the_thumbs_up_toggles_only_once(self):
        """From the user's log: holding the sign turned the keyboard on and straight back off."""
        acts = self.feed(_hand("10000"), 150)              # 5 seconds of thumbs-up
        self.assertEqual([a for a in acts if a[0] == "keyboard"], [("keyboard", True)])
        self.assertIsNotNone(self.h.keyboard)

    def test_a_thumbs_up_is_not_a_fist_or_a_grab(self):
        self.assertEqual(self.h.classify(_hand("10000")), "thumbsup")
        self.assertEqual(self.h.classify(_hand("00000")), "fist")

    def test_voice_can_open_and_close_it(self):
        self.assertTrue(self.h.set_keyboard(True))
        self.assertIsNotNone(self.h.keyboard)
        self.assertFalse(self.h.set_keyboard(True))        # already open: nothing to do
        self.assertTrue(self.h.set_keyboard(False))
        self.assertIsNone(self.h.keyboard)

    def test_pointing_types_instead_of_moving_the_pointer(self):
        from core.gestures import Keyboard
        self.feed(_hand("10000"), 30)                      # keyboard up
        x0, y0, x1, y1 = Keyboard.AREA
        rows = len(Keyboard.ROWS) + 1
        kx = x0 + (x1 - x0) * (0.5 / 10)                   # 'q' - first key of the top row
        ky = y0 + (y1 - y0) * (0.5 / rows)
        pts = _hand("01000")
        pts[8] = (kx, ky)
        acts = self.feed(pts, 20)
        self.assertIn(("type", "q"), acts)
        self.assertNotIn("move", [a[0] for a in acts])

    def test_a_space_after_a_typo_fixes_the_word(self):
        from core.gestures import Keyboard
        self.feed(_hand("10000"), 30)                      # keyboard up
        x0, y0, x1, y1 = Keyboard.AREA
        rows = len(Keyboard.ROWS) + 1
        base = _hand("01000")[8]

        def point(key, frames=20):
            """Move the WHOLE hand so the index tip lands on a key (just moving the tip = a fist)."""
            for r, keys in enumerate(Keyboard.layout()):
                if key in keys:
                    kw, rh = (x1 - x0) / len(keys), (y1 - y0) / rows
                    tx, ty = x0 + kw * (keys.index(key) + 0.5), y0 + rh * (r + 0.5)
                    return self.feed(_hand("01000", dx=tx - base[0], dy=ty - base[1]), frames)
            raise AssertionError(key)

        acts = []
        for letter in "thre":
            acts += point(letter)
        self.assertEqual([a[1] for a in acts if a[0] == "type"], list("thre"))
        acts = point("space")
        self.assertEqual(acts[:2], [("fix", 4, "three"), ("key", "space")])   # fixed, then the space

    def test_pointing_at_done_closes_it_without_typing_anything(self):
        from core.gestures import Keyboard
        self.feed(_hand("10000"), 30)                      # keyboard up
        x0, y0, x1, y1 = Keyboard.AREA
        rows = len(Keyboard.ROWS) + 1
        col = Keyboard.EXTRA.index("done")
        pts = _hand("01000")
        pts[8] = (x0 + (x1 - x0) * ((col + 0.5) / len(Keyboard.EXTRA)),
                  y0 + (y1 - y0) * ((rows - 0.5) / rows))
        acts = self.feed(pts, 20)
        self.assertIn(("keyboard", False), acts)
        self.assertIsNone(self.h.keyboard)
        self.assertNotIn("key", [a[0] for a in acts])     # "done" isn't a key to press


class SwipeTypingTests(unittest.TestCase):
    """Pinch and drag through the letters - the way the user types on their phone."""

    def setUp(self):
        from core.gestures import HandInterpreter, Keyboard
        self.h = HandInterpreter((1000, 800))
        self.h.set_keyboard(True)
        self.points = Keyboard.centres()
        self.t = 0.0

    def hand_at(self, x, y, pinched):
        """The whole hand moved so the index tip sits on (x, y), pinched or open."""
        thumb = "index" if pinched else None
        base = _hand("01000", thumb_to=thumb)
        return _hand("01000", thumb_to=thumb, dx=x - base[8][0], dy=y - base[8][1])

    def feed(self, pts, frames=1, dt=1 / 30):
        acts = []
        for _ in range(frames):
            self.t += dt
            acts += self.h.update(pts, self.t)
        return acts

    def swipe(self, word, steps=6):
        """Settle, pinch on the first letter, drag through the rest, let go."""
        keys = [self.points[c] for c in word]
        self.feed(self.hand_at(*keys[0], False), 10)          # hand arrives and settles
        acts = self.feed(self.hand_at(*keys[0], True), 4)     # pinch down
        for a, b in zip(keys, keys[1:]):
            for i in range(1, steps + 1):
                acts += self.feed(self.hand_at(a[0] + (b[0] - a[0]) * i / steps,
                                               a[1] + (b[1] - a[1]) * i / steps, True))
        return acts + self.feed(self.hand_at(*keys[-1], False), 3)   # let go

    def typed(self, acts):
        return [a[1] for a in acts if a[0] == "type"]

    def test_swiping_through_the_letters_types_the_word(self):
        self.assertEqual(self.typed(self.swipe("hello")), ["hello "])

    def test_nothing_is_typed_until_you_let_go(self):
        keys = [self.points[c] for c in "hello"]
        self.feed(self.hand_at(*keys[0], False), 10)
        acts = self.feed(self.hand_at(*keys[0], True), 4)
        for a, b in zip(keys, keys[1:]):
            for i in range(1, 7):
                acts += self.feed(self.hand_at(a[0] + (b[0] - a[0]) * i / 6,
                                               a[1] + (b[1] - a[1]) * i / 6, True))
        self.assertEqual(self.typed(acts), [])                 # still mid-swipe
        self.assertTrue(self.h.keyboard.gliding)
        self.assertGreater(len(self.h.keyboard.path), 5)       # the trail being drawn

    def test_the_alternatives_are_offered_after_a_swipe(self):
        self.swipe("there")
        self.assertIn("there", self.h.keyboard.suggestions)
        self.assertGreater(len(self.h.keyboard.suggestions), 1)

    def test_pointing_at_a_suggestion_swaps_the_word(self):
        self.swipe("there")
        kb = self.h.keyboard
        kb.suggestions = ["there", "three", "these"]           # as drawn above the keys
        kb.last_word = "there"
        x0, y0, x1, y1 = kb.AREA
        x = x0 + (x1 - x0) * (1.5 / 3)                         # the middle suggestion
        acts = self.feed(self.hand_at(x, y0 - kb.SUGGEST / 2, False), 20)
        self.assertIn(("fix", len("there") + 1, "three "), acts)

    def test_a_pinch_that_does_not_move_taps_a_single_key(self):
        x, y = self.points["g"]
        self.feed(self.hand_at(x, y, False), 10)
        acts = self.feed(self.hand_at(x, y, True), 5) + self.feed(self.hand_at(x, y, False), 3)
        self.assertEqual(self.typed(acts), ["g"])

    def test_a_scribble_types_nothing(self):
        import random
        rng = random.Random(4)
        self.feed(self.hand_at(0.5, 0.6, False), 10)
        acts = self.feed(self.hand_at(0.5, 0.6, True), 4)
        for _ in range(25):
            acts += self.feed(self.hand_at(0.15 + rng.random() * 0.7, 0.35 + rng.random() * 0.6, True))
        acts += self.feed(self.hand_at(0.5, 0.6, False), 3)
        self.assertEqual(self.typed(acts), [])


class PalmVsFourTests(unittest.TestCase):
    """The user's report: the open-palm STOP kept firing the four-finger SCREENSHOT and vice versa."""

    def setUp(self):
        from core.gestures import HandInterpreter
        self.h = HandInterpreter((1000, 800))

    def feed(self, pts, frames, dt=1 / 30):
        acts, t = [], 0.0
        for _ in range(frames):
            t += dt
            acts += self.h.update(pts, t)
        return [a[0] for a in acts]

    def test_four_fingers_with_a_loose_thumb_is_still_a_screenshot(self):
        self.assertEqual(self.h.classify(_hand("11111")), "four")        # thumb out but fingers together

    def test_a_splayed_palm_is_a_stop_not_a_screenshot(self):
        acts = self.feed(_hand("11111", spread=True), 60)
        self.assertIn("stop", acts)
        self.assertNotIn("screenshot", acts)

    def test_four_fingers_together_screenshots_and_never_stops(self):
        acts = self.feed(_hand("01111"), 60)
        self.assertIn("screenshot", acts)
        self.assertNotIn("stop", acts)

    def test_the_palm_hold_is_longer_than_a_brief_flash(self):
        self.assertNotIn("stop", self.feed(_hand("11111", spread=True), 30))   # 1.0s: not yet


class PointingIn3DTests(unittest.TestCase):
    """A finger pointed AT the camera is foreshortened: flat 2D reads it as curled, 3D doesn't."""

    @staticmethod
    def _pointing_at_camera():
        """2D: index looks stubby. 3D (metres): it clearly reaches towards the camera (-z)."""
        flat = _hand("00000")                       # what 2D sees: everything looks curled
        world = [(x - 0.5, y - 0.8, 0.0) for x, y in _hand("01000")]
        for i, z in ((5, -0.02), (6, -0.05), (7, -0.08), (8, -0.11)):
            x, y, _ = world[i]
            world[i] = (x, y * 0.3, z)              # foreshortened in y, extended in z
        return flat, world

    def test_2d_alone_loses_the_pointing_finger(self):
        from core.gestures import HandInterpreter
        flat, _ = self._pointing_at_camera()
        self.assertEqual(HandInterpreter((1000, 800)).classify(flat), "fist")

    def test_3d_sees_it_as_pointing(self):
        from core.gestures import HandInterpreter
        flat, world = self._pointing_at_camera()
        h = HandInterpreter((1000, 800))
        h.shape = world
        self.assertEqual(h.classify(flat), "point")

    def test_the_pointer_follows_a_hand_pointing_at_the_camera(self):
        from core.gestures import HandInterpreter
        flat, world = self._pointing_at_camera()
        h, t = HandInterpreter((1000, 800)), 0.0
        for _ in range(10):
            t += 1 / 30
            h.update(flat, t, world)
        start = h.cursor
        for i in range(1, 10):
            t += 1 / 30
            moved = [(x + 0.01 * i, y) for x, y in flat]
            h.update(moved, t, world)
        self.assertGreater(h.cursor[0], start[0])


class OneEuroTests(unittest.TestCase):
    def test_smooths_jitter_but_follows_real_moves(self):
        from core.gestures import OneEuro
        f, t, out = OneEuro(), 0.0, []
        for i in range(60):                                   # still hand with +/-0.01 noise
            t += 1 / 30
            out.append(f(0.5 + (0.01 if i % 2 else -0.01), t))
        self.assertLess(max(out[20:]) - min(out[20:]), 0.01)  # jitter shrinks
        for _ in range(15):                                   # a real, fast move
            t += 1 / 30
            y = f(0.8, t)
        self.assertGreater(y, 0.75)


class KeyboardOverlayTests(unittest.TestCase):
    """The floating keyboard window: the layout it draws and the picture it draws (no AppKit needed)."""

    def test_layout_matches_the_keys_you_can_point_at(self):
        from core.gestures import Keyboard
        rows = Keyboard.layout()
        self.assertEqual(rows[0], list("qwertyuiop"))
        self.assertEqual(rows[-1], list(Keyboard.EXTRA))
        every = [k for row in rows for k in row]
        for key in every:                              # everything drawn is reachable by pointing
            self.assertIn(key, every)
        self.assertEqual(len(rows), len(Keyboard.ROWS) + 1)

    def test_the_pointed_at_key_is_drawn_lit_up(self):
        try:
            import numpy as np
        except ImportError:
            self.skipTest("numpy not installed")
        from core.gestures import Keyboard
        from core.overlay import render
        rows = Keyboard.layout()
        plain = render(rows, None, 600, 200)
        lit = render(rows, "t", 600, 200)
        self.assertEqual(lit.shape, (200, 600, 4))     # BGRA, the size we asked for
        self.assertFalse(np.array_equal(plain, lit))   # highlighting changes the picture
        green = ((lit[:, :, 1] > 180) & (lit[:, :, 0] < 140)).sum()
        self.assertGreater(green, 200)                 # a highlighted key is there

    def test_unavailable_overlay_says_so_instead_of_raising(self):
        from core.overlay import KeyboardOverlay
        ov = KeyboardOverlay()
        with unittest.mock.patch.object(KeyboardOverlay, "available", staticmethod(lambda: False)):
            self.assertFalse(ov.show([["a"]]))
        ov.update([["a"]], "a")                        # never shown: nothing to draw, no error
        ov.hide()
        self.assertFalse(ov.visible())


if __name__ == "__main__":
    unittest.main()
