"""Control your Mac/PC with your hand through the webcam.

With MediaPipe hand landmarks (21 points per hand - `pip install mediapipe` + the hand_landmarker.task
model), the hand works like a mouse:

  point (index finger up)        move the pointer (smoothed; hand anywhere in view)
  pinch thumb + index            click  (pinch twice quickly = double-click; hold the pinch and move = drag)
  pinch thumb + middle finger    right-click
  two fingers (index + middle)   scroll like a joystick: move the hand up/down from where you started -
                                 further = faster
  thumbs-up (hold)               show/hide the point-and-type keyboard
  flick 3 fingers                left/right = previous/next tab, up = switch app, down = close tab
  flick 4 fingers                left/right = previous/next desktop
  three fingers (hold)           identify what you're holding (vision)
  four fingers (hold)            screenshot
  open palm (hold)               stop hand control          fist = rest (nothing happens)

Without MediaPipe it falls back to skin-colour finger counting inside a box: 1 finger = scroll down,
2 = scroll up (hold), 3 = identify, 4 = screenshot, open palm = stop.

Privacy: only runs from an explicit command you approve (broker gates it on the SENSITIVE 'camera'
capability), never a background task. The preview window (or an open palm) stops it.

On macOS the camera loop runs in its own process (`python -m core.gestures`): OpenCV's preview window
must own the main thread there, which inside JARVIS belongs to the Tk panel. Events come back to the
panel as JSON lines on stdout. Windows keeps the in-process thread. Each run writes a short diagnostics
log (fps, detection rate, poses, actions) to <data dir>/hand_control.log for tuning.
"""
from __future__ import annotations

import collections
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time

_WINDOW = "JARVIS hand control"
_ACTIVE = None
_LOCK = threading.Lock()


# ---- pointer smoothing --------------------------------------------------------------------------

class OneEuro:
    """One-Euro filter (Casiez et al.): heavy smoothing when the hand is still (kills jitter), light
    smoothing when it moves fast (no lag). Values are normalised 0..1 camera coordinates."""

    def __init__(self, min_cutoff: float = 1.2, beta: float = 6.0, d_cutoff: float = 1.0):
        self.min_cutoff, self.beta, self.d_cutoff = min_cutoff, beta, d_cutoff
        self._x = self._dx = self._t = None

    @staticmethod
    def _alpha(cutoff: float, dt: float) -> float:
        tau = 1.0 / (2 * math.pi * cutoff)
        return 1.0 / (1.0 + tau / dt)

    def reset(self):
        self._x = self._dx = self._t = None

    def __call__(self, x: float, t: float) -> float:
        if self._t is None:
            self._x, self._dx, self._t = x, 0.0, t
            return x
        dt = max(1e-3, t - self._t)
        dx = (x - self._x) / dt
        self._dx += self._alpha(self.d_cutoff, dt) * (dx - self._dx)
        cutoff = self.min_cutoff + self.beta * abs(self._dx)
        self._x += self._alpha(cutoff, dt) * (x - self._x)
        self._t = t
        return self._x


# ---- landmarks -> actions (pure logic, no camera/OS, unit-tested) --------------------------------

_VOCAB = None


def vocabulary():
    """Words swipe typing can produce - the everyday list plus the ones you've typed yourself."""
    global _VOCAB
    if _VOCAB is None:
        from core import glide
        store = None
        try:
            from core import oslayer
            store = oslayer.user_data_dir() / "typed_words.json"
        except Exception:
            store = None
        _VOCAB = glide.Vocabulary(store)
    return _VOCAB


class Keyboard:
    """A keyboard you type by POINTING at it (no pinching): the fingertip's position in the camera frame
    picks a key, and resting on it for a moment types it. Holding still repeats, so double letters
    ("three") work without moving away. On macOS the layout pops up in its own floating window over
    whatever you're using (see core/overlay.py) - it's click-through and never takes focus, so the
    letters land in the app you were already in. Elsewhere it's drawn in the preview window."""

    ROWS = ("qwertyuiop", "asdfghjkl", "zxcvbnm")
    EXTRA = ("space", "back", "enter", "done")
    SUGGEST = 0.085                        # the strip of alternative words just above the keys
    GLIDE_MIN = 1.2                        # key-widths a path must cover to be a swipe, not a tap
    AREA = (0.04, 0.30, 0.96, 0.98)        # where the keyboard sits in the camera frame
    DWELL = 0.30                           # s resting on a key before it types
    REPEAT = 0.70                          # s to repeat while you stay on the same key
    STICKY = 0.30                          # how far into the next key you must go for it to take over
    MOVING = 0.75                          # frame-widths/s: sweeping faster than this doesn't type
    SETTLE = 0.55                          # the speed filter, per frame (0-1: higher = quicker to react)

    @classmethod
    def layout(cls):
        """The rows of keys, the way both the floating window and the preview draw them."""
        return [list(row) for row in cls.ROWS] + [list(cls.EXTRA)]

    def __init__(self):
        self.key = None                    # key under the fingertip
        self.key_since = 0.0
        self.last_typed = 0.0
        self.typed_key = None
        self.word = ""                     # the word being typed, for autocorrect
        self.speed = 0.0                   # how fast the fingertip is moving across the keys
        self._at = None                    # last (x, y, t)
        self.path = []                     # the swipe being drawn, while the pinch is held
        self.gliding = False
        self.suggestions = []              # other words that swipe could have been
        self.last_word = ""                # what the last swipe typed, so a suggestion can replace it

    @classmethod
    def centres(cls):
        """The middle of every key - swipe typing measures your path against these."""
        from core import glide
        return glide.centres(cls.layout(), cls.AREA)

    @classmethod
    def key_width(cls):
        from core import glide
        return glide.key_size(cls.layout(), cls.AREA)[0]

    def cell(self, key):
        """(x0, y0, x1, y1) of a key in the frame - the box you have to be inside to pick it."""
        x0, y0, x1, y1 = self.AREA
        if str(key).startswith("sug") and self.suggestions:
            n = len(self.suggestions)
            i = int(str(key)[3:])
            return x0 + (x1 - x0) * i / n, y0 - self.SUGGEST, x0 + (x1 - x0) * (i + 1) / n, y0
        rows = self.layout()
        rh = (y1 - y0) / len(rows)
        for r, keys in enumerate(rows):
            if key in keys:
                kw = (x1 - x0) / len(keys)
                c = keys.index(key)
                return x0 + c * kw, y0 + r * rh, x0 + (c + 1) * kw, y0 + (r + 1) * rh
        return None

    def _still_on(self, key, x: float, y: float) -> bool:
        """Is the fingertip still on this key, allowing a STICKY overhang into its neighbours?"""
        box = self.cell(key)
        if box is None:
            return False
        kx0, ky0, kx1, ky1 = box
        ox, oy = (kx1 - kx0) * self.STICKY, (ky1 - ky0) * self.STICKY
        return kx0 - ox <= x <= kx1 + ox and ky0 - oy <= y <= ky1 + oy

    def _glide(self, x: float, y: float, t: float):
        """While the pinch is held we just collect the path - nothing is typed until you let go."""
        if not self.gliding:
            self.gliding, self.path, self.suggestions = True, [], []
        if not self.path or math.dist(self.path[-1], (x, y)) > 0.004:
            self.path.append((x, y))
        self.key, self.key_since, self.typed_key = self.key_at(x, y), t, None
        self.speed, self._at = 0.0, (x, y, t)
        return None

    def _accept(self, key, t):
        """Book-keeping shared by every way a key gets typed."""
        self.typed_key, self.last_typed = key, t
        if not str(key).startswith("sug"):
            self.suggestions = []      # you've moved on: the swipe's alternatives are stale
        if key == "back":
            self.word = self.word[:-1]
        elif key not in self.EXTRA and not str(key).startswith("sug"):
            self.word += key
        return key

    def _finish_glide(self, t):
        """The pinch is released: a short path is a tap on one key, a longer one is a swiped word."""
        path, self.path = self.path, []
        if not path:
            return None
        span = max(math.dist(path[0], q) for q in path)
        if span < self.GLIDE_MIN * self.key_width():     # barely moved: you tapped that key
            key = self.key_at(*path[-1])
            return self._accept(key, t) if key else None
        from core import glide
        words, _ = glide.decode(path, self.centres(), self.key_width(), vocabulary(),
                                deep=glide.dictionary_words)
        self.suggestions = words[:3]
        if not words:
            return None                    # nothing looked like a word - better than typing rubbish
        self.word, self.last_word = "", words[0]
        return words[0]

    def pick(self, index: int):
        """Swap the word a swipe just typed for one of the alternatives above the keys:
        (letters to rub out, what to type instead)."""
        if not self.last_word or not 0 <= index < len(self.suggestions):
            return None
        word = self.suggestions[index]
        back, self.last_word = len(self.last_word) + 1, word
        return back, word + " "

    def progress(self, t: float) -> float:
        """0 to 1: how close the key under your finger is to typing - drawn as a filling bar."""
        if self.key is None or self.speed > self.MOVING:
            return 0.0
        if self.typed_key is None:
            return min(1.0, max(0.0, (t - self.key_since) / self.DWELL))
        return min(1.0, max(0.0, (t - self.last_typed) / self.REPEAT))

    def finish_word(self):
        """At a space or enter: (letters to rub out, the word you meant) if the last word was mistyped."""
        word, self.word = self.word, ""
        if len(word) < 3:
            return None
        try:
            from core.wordfix import correct
        except Exception:
            return None
        fixed = correct(word)
        vocabulary().learn(fixed or word)     # your own words, so swiping can find them next time
        return (len(word), fixed) if fixed and fixed != word else None

    def key_at(self, x: float, y: float):
        """Which key is at this point in the frame (None outside the keyboard)."""
        x0, y0, x1, y1 = self.AREA
        if self.suggestions and x0 <= x <= x1 and y0 - self.SUGGEST <= y < y0:
            n = len(self.suggestions)      # the alternatives a swipe offers, above the top row
            return f"sug{min(n - 1, int((x - x0) / (x1 - x0) * n))}"
        if not (x0 <= x <= x1 and y0 <= y <= y1):
            return None
        rows = len(self.ROWS) + 1
        row = min(rows - 1, int((y - y0) / (y1 - y0) * rows))
        if row < len(self.ROWS):
            letters = self.ROWS[row]
            col = min(len(letters) - 1, int((x - x0) / (x1 - x0) * len(letters)))
            return letters[col]
        col = min(len(self.EXTRA) - 1, int((x - x0) / (x1 - x0) * len(self.EXTRA)))
        return self.EXTRA[col]

    def update(self, x: float, y: float, t: float, down: bool = False):
        """The key (or whole swiped word) to send now, or None.

        `down` is the pinch: hold it and drag to SWIPE a word the way a phone keyboard does;
        without it, rest on a key and it types, repeating if you stay."""
        if down:
            return self._glide(x, y, t)
        if self.gliding:                       # you let go: work out what the path spelled
            self.gliding = False
            return self._finish_glide(t)
        if self._at:
            dt = max(1e-3, t - self._at[2])
            moving = math.hypot(x - self._at[0], y - self._at[1]) / dt
            self.speed += self.SETTLE * (moving - self.speed)   # smoothed: one jumpy frame isn't a sweep
        self._at = (x, y, t)
        key = self.key_at(x, y)
        if key != self.key and self.key is not None and self._still_on(self.key, x, y):
            key = self.key                     # grazing the edge of the next key doesn't switch to it
        if key != self.key:
            self.key, self.key_since, self.typed_key = key, t, None
        if key is None:
            return None
        if self.speed > self.MOVING:
            self.key_since = t                 # still sweeping: the rest starts when you slow down
            return None
        if self.typed_key is None:
            if t - self.key_since < self.DWELL:
                return None
        elif t - self.last_typed < self.REPEAT:    # still resting on it: type it again
            return None
        return self._accept(key, t)


class HandInterpreter:
    """Turns a stream of 21-point hand landmarks (normalised, mirrored like a mirror) into mouse actions:
      ("move", x, y) ("down", button, clicks) ("up", button) ("drag", x, y) ("scroll", px, up)
      ("identify",) ("screenshot",) ("stop",)
    Screen coordinates come from `screen` (w, h)."""

    # Pointer mapping. "relative" (default) works like a trackpad: the pointer follows how your hand
    # MOVES, from wherever it is, so you can rest your elbow on the desk and keep your hand low - no
    # holding it up inside a box (that caused arm ache). Dropping your hand and raising it again just
    # re-centres, like lifting a mouse. "absolute" is the old fixed-box mapping (gestures.pointer_mode).
    GAIN = 2000.0          # screen px per full-frame hand movement, before acceleration
    ACCEL = (0.45, 1.7)    # slow hand = fine control, fast flick = across the screen
    BOX_W, BOX_H, BOX_CX, BOX_CY = 0.76, 0.62, 0.5, 0.45
    PINCH_ON, PINCH_OFF = 0.26, 0.40       # thumb-tip distance / palm size, with hysteresis
    PINCH_FRAMES = 2                       # a pinch must hold this many frames (passing shapes don't click)
    SETTLE = 0.25                          # s after the hand appears before any click can happen
    CLICK_FREEZE = 0.22                    # s the pointer holds still after a pinch (clean clicks)
    DOUBLE_CLICK = 0.45                    # s between pinches that counts as a double-click
    DEADZONE = 3.0                         # px: smaller pointer changes are ignored (no micro-jitter)
    HOLD = {"point": 0.1, "two": 0.15, "three": 1.0, "four": 0.9, "palm": 1.3}
    COOLDOWN = 3.0
    SWIPE_MIN = 0.10       # how far the hand must travel (fraction of the frame) to count as a swipe
    SWIPE_TIME = 0.6       # ...and how quickly
    SWIPE_COOLDOWN = 0.8
    SWIPES = {             # pose -> {direction: shortcut}
        "three": {"left": "prev_tab", "right": "next_tab", "up": "switch_app", "down": "close_tab"},
        "four": {"left": "prev_desktop", "right": "next_desktop"},
    }

    def __init__(self, screen=(1440, 900), speed: float = 1.0, mode: str = "relative"):
        self.sw, self.sh = screen
        speed = min(max(float(speed or 1.0), 0.3), 3.0)
        self.mode = "absolute" if str(mode).lower().startswith("abs") else "relative"
        self.gain = self.GAIN * speed
        self._anchor = None            # hand position when the current pointing gesture began
        self._track_idx = 8            # index fingertip (knuckle while pinching, palm centre while grabbing)
        self.grab = False              # open palm then close = grab and drag, open again to let go
        self.keyboard = None           # a Keyboard while point-to-type mode is on
        self.kb_armed = False          # the current thumbs-up has already toggled the keyboard
        self.swipe_from = None         # (x, y, t) where the current 3/4-finger gesture started
        self.swipe_done = False        # a swipe already fired for this gesture
        self.next_swipe = 0.0
        self.grab_ended = -1e9
        self.palm_at = -1e9            # "no palm seen yet" - a fist at startup must not count as a grab
        w, h = min(0.98, self.BOX_W / speed), min(0.98, self.BOX_H / speed)
        cx = min(max(self.BOX_CX, w / 2), 1 - w / 2)
        cy = min(max(self.BOX_CY, h / 2), 1 - h / 2)
        self.BOX = (cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2)
        # heavy smoothing while nearly still (hand tremor), still keeps up with a real move
        self.fx, self.fy = OneEuro(0.45, 1.6), OneEuro(0.45, 1.6)
        self._cand, self._cand_frames = None, 0
        self.hand_since = None
        self.shape = None              # 3D landmarks for this frame, when MediaPipe provides them
        self.votes = collections.deque(maxlen=5)
        self.pose, self.pose_since = "none", 0.0
        self.pinch = None                  # None | "left" | "right"
        self.pinch_since = 0.0
        self.cursor = None                 # last emitted screen position
        self.last_click = (0.0, None)
        self.scroll_anchor = None
        self.next_fire = 0.0
        self.label = ""

    # -- geometry (3D when MediaPipe gives it, else flat 2D) --
    def _d(self, p, a, b):
        shape = self.shape or p
        return math.dist(shape[a], shape[b])

    def fingers(self, p):
        """(thumb, index, middle, ring, pinky) extended?"""
        d = lambda a, b: self._d(p, a, b)  # noqa: E731
        ext = [d(tip, 0) > d(pip, 0) * 1.1 for tip, pip in ((8, 6), (12, 10), (16, 14), (20, 18))]
        palm = d(0, 9) or 1e-6
        thumb = d(4, 5) / palm > 0.55 and d(4, 0) > d(3, 0)
        return (thumb, *ext)

    def spread(self, p) -> float:
        """How far apart the fingertips are, relative to the palm - an open palm is splayed, the
        four-finger screenshot sign is not."""
        return self._d(p, 8, 20) / (self._d(p, 0, 9) or 1e-6)

    def _pinch_state(self, p):
        d = lambda a, b: self._d(p, a, b)  # noqa: E731
        palm = d(0, 9) or 1e-6
        # a finger curled into a fist also ends near the thumb - only count it if it isn't curled
        left_ok = d(8, 0) > d(6, 0) * 0.9
        # right-click = fold the index and touch thumb to middle; with the index still up (two-finger
        # scroll) a thumb drifting near the middle finger must NOT right-click
        right_ok = d(12, 0) > d(10, 0) * 0.9 and d(8, 0) <= d(6, 0) * 1.1
        rl, rr = d(4, 8) / palm, d(4, 12) / palm
        if self.pinch == "left":
            return "left" if rl < self.PINCH_OFF else None
        if self.pinch == "right":
            return "right" if rr < self.PINCH_OFF else None
        # index and middle tips sit close together, so pick the fingertip the thumb is clearly nearest
        if right_ok and rr < self.PINCH_ON and rr < rl * 0.8:
            return "right"
        if left_ok and rl < self.PINCH_ON and rl <= rr:
            return "left"
        return None

    def _swipe(self, p, pose, t, acts) -> bool:
        """Flick the hand while holding 3 or 4 fingers: 3 = tabs (left/right), switch app (up), close
        tab (down); 4 = desktops. Returns True when a swipe fired (so the hold gesture is skipped)."""
        x, y = p[9]                               # palm centre: steadier than a fingertip
        if self.swipe_from is None or self.swipe_from[3] != pose:
            self.swipe_from = (x, y, t, pose)
            self.swipe_done = False
            return False
        x0, y0, t0, _ = self.swipe_from
        if t - t0 > self.SWIPE_TIME:              # too slow to be a flick - start measuring again
            self.swipe_from = (x, y, t, pose)
            self.swipe_done = False               # ...and a fresh flick may fire (swipe, settle, swipe)
            return False
        if self.swipe_done or t < self.next_swipe:
            return self.swipe_done
        dx, dy = x - x0, y - y0
        if max(abs(dx), abs(dy)) < self.SWIPE_MIN:
            return False
        direction = ("right" if dx > 0 else "left") if abs(dx) > abs(dy) else ("down" if dy > 0 else "up")
        shortcut = self.SWIPES[pose].get(direction)
        if not shortcut:
            return False
        acts.append(("shortcut", shortcut))
        self.label = shortcut.replace("_", " ")
        self.swipe_done = True
        self.next_swipe = t + self.SWIPE_COOLDOWN
        return True

    def _debounced_pinch(self, raw, t):
        """An engaged pinch stays until released. A NEW one must hold PINCH_FRAMES frames, the hand must
        have settled, and a left click must come from pointing - so opening a fist, or a thumb drifting
        while you scroll, can't click."""
        if self.pinch:
            return raw if raw == self.pinch else None
        if raw != self._cand:
            self._cand, self._cand_frames = raw, 0
        self._cand_frames += bool(raw)
        if not raw or self._cand_frames < self.PINCH_FRAMES or t - self.hand_since < self.SETTLE:
            return None
        if raw == "left" and self.pose not in ("point", "pinch"):
            return None
        return raw

    KB_HOLD = 0.7          # s to hold a thumbs-up to show/hide the keyboard
    SPREAD_PALM = 0.9      # index-to-pinky tip spread that says "open palm" rather than "four fingers"
    GRAB_WINDOW = 1.6      # s: closing the hand this soon after opening it is a GRAB, not a stop
    GRAB_GRACE = 1.5       # s after letting go before an open palm can stop hand control again

    def classify(self, p) -> str:
        thumb, i, m, r, k = self.fingers(p)
        if thumb and not (i or m or r or k):
            return "thumbsup"                # thumbs up: show/hide the keyboard
        if i and not (m or r or k):
            return "point"
        if i and m and not (r or k):
            return "two"
        if i and m and r and not k:
            return "three"
        if i and m and r and k:
            # STOP (open palm) vs SCREENSHOT (four fingers): the palm is splayed with the thumb out;
            # four fingers are held together with the thumb tucked. Both are needed, so a slightly
            # open thumb can't stop hand control by mistake.
            return "palm" if (thumb and self.spread(p) >= self.SPREAD_PALM) else "four"
        if not (i or m or r or k):
            return "fist"
        return "other"

    def _to_screen(self, p, t, pointing: bool):
        """Where the pointer should be now. Normally the INDEX TIP, so just waggling the finger moves the
        pointer (no need to move the whole arm); while pinching it switches to the knuckle, which stays
        put as the finger closes, so a click doesn't drag the pointer with it."""
        idx = 9 if self.grab else (5 if self.pinch else 8)
        if idx != self._track_idx:          # switch tracked point without the pointer jumping
            self._track_idx = idx
            self._anchor = None
            self.fx.reset()
            self.fy.reset()
        nx, ny = self.fx(p[idx][0], t), self.fy(p[idx][1], t)
        if self.mode == "absolute":
            x0, y0, x1, y1 = self.BOX
            return (min(max((nx - x0) / (x1 - x0), 0.0), 1.0) * (self.sw - 1),
                    min(max((ny - y0) / (y1 - y0), 0.0), 1.0) * (self.sh - 1))
        if not pointing:                      # hand resting/other gesture: remember where it is, don't move
            self._anchor = (nx, ny, t)
            return self.cursor
        if self.cursor is None:
            self.cursor = (self.sw / 2, self.sh / 2)
        if self._anchor is None:
            self._anchor = (nx, ny, t)
            return self.cursor
        ax, ay, at = self._anchor
        dx, dy = nx - ax, ny - ay
        dt = max(1e-3, t - at)
        lo, hi = self.ACCEL
        accel = min(hi, max(lo, lo + 2.5 * math.hypot(dx, dy) / dt))   # hand speed -> pointer gain
        self._anchor = (nx, ny, t)
        return (min(max(self.cursor[0] + dx * self.gain * accel, 0), self.sw - 1),
                min(max(self.cursor[1] + dy * self.gain * accel, 0), self.sh - 1))

    # -- main step --
    def set_keyboard(self, on: bool) -> bool:
        """Turn point-to-type on/off from outside (a voice or typed command)."""
        want = bool(on)
        if want == (self.keyboard is not None):
            return False
        self.keyboard = Keyboard() if want else None
        return True

    def update(self, p, t: float, world=None) -> list:
        """p: 21 (x, y) points in the frame. world: the same points in 3D (metres), when available -
        used for every finger/pinch measurement so a finger pointing at the camera still reads as
        extended (flat 2D would see it as curled)."""
        self.shape = world
        acts = []
        if p is None:                      # hand lost: never leave a button stuck down
            if self.pinch:
                acts.append(("up", self.pinch))
            if self.grab:
                acts.append(("up", "left"))
            self.grab, self.palm_at = False, -1e9
            self.pinch, self.scroll_anchor, self.label = None, None, ""
            self._cand, self._cand_frames, self.hand_since, self._anchor = None, 0, None, None
            self._track_idx = 8
            self.votes.clear()
            self.pose = "none"
            self.fx.reset()
            self.fy.reset()
            return acts

        if self.hand_since is None:
            self.hand_since = t
        pinch = self._debounced_pinch(self._pinch_state(p), t)
        self.votes.append(self.classify(p))
        top, n = collections.Counter(self.votes).most_common(1)[0]
        pose = "pinch" if pinch else (top if n * 2 > len(self.votes) else self.pose)
        if pose != self.pose:
            self.pose, self.pose_since = pose, t
            if pose != "two":
                self.scroll_anchor = None
            if pose not in self.SWIPES:
                self.swipe_from, self.swipe_done = None, False
        held = t - self.pose_since
        # Keyboard on/off: a thumbs-up held for a moment. Fires ONCE per thumbs-up - you have to drop
        # the sign and make it again to toggle back (holding it used to flip it straight off again).
        if pose == "thumbsup":
            if held >= self.KB_HOLD and not self.kb_armed:
                self.kb_armed = True
                self.keyboard = None if self.keyboard else Keyboard()
                acts.append(("keyboard", bool(self.keyboard)))
            self.label = ("keyboard on - point at the letters" if self.keyboard else "keyboard off") \
                if self.kb_armed else "hold the thumbs-up..."
            return acts
        self.kb_armed = False
        # While the keyboard is up, pointing types instead of moving the pointer.
        if self.keyboard is not None:
            if pose == "palm" and held >= self.HOLD["palm"]:
                acts.append(("stop",))
                return acts
            if pose in ("point", "pinch", "two"):
                kb = self.keyboard
                # Pinch and drag = swipe a whole word, the way you type on your phone.
                key = kb.update(p[8][0], p[8][1], t, down=pinch == "left")
                if key == "done":                 # "done" closes the keyboard, it isn't a key to press
                    self.keyboard = None
                    acts.append(("keyboard", False))
                elif isinstance(key, str) and key.startswith("sug"):
                    chosen = kb.pick(int(key[3:]))    # you pointed at a different word: swap it in
                    if chosen:
                        acts.append(("fix", chosen[0], chosen[1]))
                elif key in Keyboard.EXTRA:
                    if key in ("space", "enter"):     # word finished: fix it the way a phone would
                        fix = kb.finish_word()
                        if fix:
                            acts.append(("fix", fix[0], fix[1]))
                    acts.append(("key", key))
                elif key and len(key) == 1:
                    acts.append(("type", key))
                elif key:
                    acts.append(("type", key + " "))  # a swiped word arrives whole, with its space
                self.label = ("swiping..." if kb.gliding else f"keyboard: {kb.key or '-'}") \
                    if self.keyboard else "keyboard off"
            return acts
        # GRAB: open your palm, then close it - like picking something up. Moving the closed hand drags;
        # opening it again drops. (Holding the palm OPEN is still the stop gesture.)
        raw_pose = self.votes[-1] if self.votes else "none"
        if pose in ("palm", "four") or raw_pose in ("palm", "four"):
            self.palm_at = t                    # an open hand, splayed or not - both count as "opened"
        elif pose in ("point", "two", "three", "pinch"):
            self.palm_at = -1e9                 # you did something else in between: no longer a grab
        closed = pose == "fist" or (raw_pose == "fist" and pose in ("other", "fist"))
        if not self.grab and closed and 0 < t - self.palm_at <= self.GRAB_WINDOW:
            self.grab = True
            if self.pinch:                      # never hold two buttons at once
                acts.append(("up", self.pinch))
                self.pinch = None
            acts.append(("down", "left", 1))
            self.label = "grab"
        elif self.grab and not closed and pose in ("palm", "four", "point", "two", "three"):
            self.grab = False
            self.grab_ended = t
            acts.append(("up", "left"))
            self.label = "let go"
        pointer = self.grab or (pose in ("point", "pinch") and (pose == "pinch" or held >= self.HOLD["point"]))
        sx, sy = self._to_screen(p, t, pointer) or (self.cursor or (self.sw / 2, self.sh / 2))

        # pinch edges -> button down/up
        if pinch != self.pinch:
            if self.pinch:
                acts.append(("up", self.pinch))
            if pinch:
                clicks = 1
                last_t, last_pos = self.last_click
                if pinch == "left" and t - last_t < self.DOUBLE_CLICK and last_pos and \
                        math.dist(last_pos, (sx, sy)) < 40:
                    clicks = 2
                pos = self.cursor or (sx, sy)
                acts.append(("down", pinch, clicks))
                self.last_click = (t, pos) if pinch == "left" else self.last_click
                self.pinch_since = t
            self.pinch = pinch

        if pointer:
            frozen = self.pinch and t - self.pinch_since < self.CLICK_FREEZE
            if not frozen and (self.cursor is None or math.dist(self.cursor, (sx, sy)) >= self.DEADZONE):
                acts.append(("drag" if (self.grab or self.pinch == "left") else "move", sx, sy))
                self.cursor = (sx, sy)
            if self.grab:
                self.label = "grabbing - open your hand to drop"
            else:
                self.label = {"left": "click / drag", "right": "right-click"}.get(self.pinch, "pointer")
        elif pose == "two" and held >= self.HOLD["two"]:
            y = p[5][1]
            if self.scroll_anchor is None:
                self.scroll_anchor = y
            off = y - self.scroll_anchor
            if abs(off) > 0.03:
                speed = min(90.0, (abs(off) - 0.03) * 900)
                acts.append(("scroll", int(max(4, speed)), off < 0))   # hand up = scroll up
                self.label = "scroll up" if off < 0 else "scroll down"
            else:
                self.label = "scroll (move hand up/down)"
        elif pose in self.SWIPES and self._swipe(p, pose, t, acts):
            pass                                  # a flick fired a shortcut; don't also fire the one-shot
        elif pose == "palm" and t - self.grab_ended < self.GRAB_GRACE:
            self.label = "let go"            # the open hand that ended a grab must not stop hand control
        elif pose in ("three", "four", "palm") and held >= self.HOLD[pose] and t >= self.next_fire:
            acts.append({"three": ("identify",), "four": ("screenshot",), "palm": ("stop",)}[pose])
            self.label = {"three": "identify", "four": "screenshot", "palm": "stop"}[pose]
            self.next_fire = t + self.COOLDOWN
        elif pose in ("fist", "other"):
            self.label = "rest"
        return acts


class TwoHands:
    """What two hands do that one cannot: pinch a picture bigger, or smaller.

    Pure logic - landmarks in, actions out - so the thresholds can be argued with in a test rather
    than in front of a webcam. Both hands have to be pinching before anything happens: hands drift
    in and out of shot all the time, and a zoom that fires because you reached for your tea is worse
    than no zoom at all.
    """

    PINCH = 0.42          # thumb-to-index, in palm widths, to count as holding something
    STEP = 0.18           # how much further apart your hands must go for one step of zoom
    SETTLE = 0.25         # seconds of both hands pinching before the first step

    def __init__(self):
        self.holding = False
        self.since = 0.0
        self.span = 0.0          # the distance the last step was taken at

    @staticmethod
    def _palm(points) -> float:
        return max(1e-6, math.dist(points[0][:2], points[9][:2]))

    @classmethod
    def pinched(cls, points) -> bool:
        return math.dist(points[4][:2], points[8][:2]) / cls._palm(points) < cls.PINCH

    @staticmethod
    def _grip(points):
        """Where the hand is holding: between thumb and forefinger."""
        (ax, ay), (bx, by) = points[4][:2], points[8][:2]
        return ((ax + bx) / 2, (ay + by) / 2)

    def update(self, hands, now: float) -> list:
        """One frame. Returns [("zoom", +1 or -1)] when a step is due."""
        if len(hands) < 2 or not all(self.pinched(h) for h in hands[:2]):
            self.holding = False
            return []
        # measured against the hands themselves, so it means the same near and far from the camera
        scale = (self._palm(hands[0]) + self._palm(hands[1])) / 2
        (ax, ay), (bx, by) = self._grip(hands[0]), self._grip(hands[1])
        span = math.dist((ax, ay), (bx, by)) / scale
        if not self.holding:
            self.holding, self.since, self.span = True, now, span
            return []
        if now - self.since < self.SETTLE:
            return []
        # A tolerance, because a movement of exactly one step lands on 0.9999999 as often as on
        # 1.0000001, and which of those you get should not decide whether the picture zooms.
        moved = span - self.span
        steps = int(abs(moved) / self.STEP + 1e-6) * (1 if moved > 0 else -1)
        if not steps:
            return []
        self.span += steps * self.STEP
        return [("zoom", 1 if steps > 0 else -1)] * min(abs(steps), 3)


class LandmarkTracker:
    """MediaPipe's hand-landmark model. `create()` returns None when mediapipe or the model file is
    missing (the caller then falls back to skin-colour counting)."""

    def __init__(self, landmarker):
        self._lm = landmarker
        self._t0 = time.monotonic()

    @classmethod
    def create(cls):
        try:
            from mediapipe.tasks.python import BaseOptions, vision
            from core.oslayer import user_data_dir
        except Exception:
            return None
        model = user_data_dir() / "models" / "hand_landmarker.task"
        if not model.is_file():
            return None
        try:
            opts = vision.HandLandmarkerOptions(
                base_options=BaseOptions(model_asset_path=str(model), delegate=BaseOptions.Delegate.CPU),
                running_mode=vision.RunningMode.VIDEO, num_hands=2,
                min_hand_detection_confidence=0.6, min_hand_presence_confidence=0.5,
                min_tracking_confidence=0.5)
            return cls(vision.HandLandmarker.create_from_options(opts))
        except Exception:
            return None

    def detect(self, frame_bgr, cv2):
        """(2D points in the frame, 3D points in metres) for the leading hand, or (None, None).

        The 3D ("world") points are what make a finger pointed AT the camera still read as extended -
        flat 2D distances foreshorten to nothing and the hand looks like a fist."""
        hands = self.detect_all(frame_bgr, cv2)
        if not hands:
            return None, None
        return hands[0]["points"], hands[0]["world"]

    def detect_all(self, frame_bgr, cv2) -> list[dict]:
        """Every hand in view: [{points, world, side}], leftmost in the frame first.

        Two hands, because one is not enough for any of the things people do with two: pinching a
        picture bigger, or spelling in an alphabet like BSL where the other hand is half the letter.
        The pointer still follows one hand - the first of these - so nothing that worked before
        starts behaving differently when your other hand wanders into shot."""
        import mediapipe as mp
        rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
        image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
        result = self._lm.detect_for_video(image, int((time.monotonic() - self._t0) * 1000))
        if not result.hand_landmarks:
            return []
        worlds = getattr(result, "hand_world_landmarks", None) or []
        sides = getattr(result, "handedness", None) or []
        hands = []
        for i, marks in enumerate(result.hand_landmarks):
            side = ""
            if i < len(sides) and sides[i]:
                side = str(getattr(sides[i][0], "category_name", "") or "").lower()
            hands.append({"points": [(pt.x, pt.y) for pt in marks],
                          "world": ([(pt.x, pt.y, pt.z) for pt in worlds[i]]
                                    if i < len(worlds) else None),
                          "side": side})
        hands.sort(key=lambda h: h["points"][0][0])      # leftmost first, so the order is stable
        return hands


def fingers_up(pts) -> int:
    """Extended-finger count (0-5) from 21 landmarks."""
    return sum(HandInterpreter().fingers(pts))


class _Diag:
    """Once-a-second summary lines in <data dir>/hand_control.log, so a run can be tuned afterwards."""

    def __init__(self):
        self.f = None
        try:
            from core.oslayer import user_data_dir
            self.f = open(user_data_dir() / "hand_control.log", "w", encoding="utf-8")
        except OSError:
            pass
        self._reset(time.time())

    def _reset(self, t):
        self.t0, self.frames, self.hands = t, 0, 0
        self.poses = collections.Counter()
        self.acts = collections.Counter()

    def line(self, text):
        if self.f:
            self.f.write(time.strftime("%H:%M:%S ") + text + "\n")
            self.f.flush()

    def frame(self, t, hand, pose, acts):
        self.frames += 1
        self.hands += bool(hand)
        self.poses[pose] += 1
        for a in acts:
            self.acts[a[0] if a[0] not in ("down", "up") else f"{a[0]}-{a[1]}"] += 1
        if t - self.t0 >= 1.0:
            dt = t - self.t0
            self.line(f"fps={self.frames / dt:.1f} hand={100 * self.hands // max(1, self.frames)}% "
                      f"poses={dict(self.poses)} actions={dict(self.acts)}")
            self._reset(t)


# ---- the camera loop --------------------------------------------------------------------------

def _warm_autocorrect():
    """The word list takes a moment to read - do it when the keyboard opens, not mid-sentence."""
    try:
        from core import wordfix
        wordfix.dictionary()
    except Exception:
        pass


class GestureController:
    def __init__(self, runner, emit=None, camera_index=0, hold_scroll=0.2, hold_action=0.6, cooldown=3.0,
                 scroll_px=(18, 70), ramp_secs=1.5, vote_frames=7):
        self.runner = runner or (lambda cmd: None)
        self.emit = emit or (lambda *a: None)
        self.camera_index = camera_index
        # skin-colour fallback tuning
        self.hold_scroll = hold_scroll
        self.hold_action = hold_action
        self.cooldown = cooldown
        self.scroll_px = scroll_px
        self.ramp_secs = ramp_secs
        self.vote_frames = vote_frames
        self.error = None
        self.fixed = ("", 0.0)         # the last autocorrect, to show on the keyboard for a moment
        self.signing = False           # fingerspelling: shapes read as letters instead of pointing
        self.speller = None
        self._away_since = 0.0
        self._stop = threading.Event()
        self._thread = None

    def start(self):
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()

    def running(self):
        return self._thread is not None and self._thread.is_alive()

    def command(self, text: str) -> str:
        """'keyboard on' / 'keyboard off' from a typed or spoken command."""
        hand = getattr(self, "_hand", None)
        if hand is None:
            return "Hand control is still starting up."
        if "keyboard" in text:
            on = "off" not in text
            hand.set_keyboard(on)
            return ("Keyboard's up on screen - point at a letter and rest on it." if on
                else "Keyboard away.")
        if "sign" in text or "spell" in text:
            from core import signs

            wanted = ""
            for name in signs.Alphabet.available():
                if re.search(rf"\b{re.escape(name)}\b", text, re.IGNORECASE):
                    wanted = name
                    break
            return self.set_signing("off" not in text and "stop" not in text, wanted)
        return f"I don't know the hand-control command {text!r}."

    def set_signing(self, on: bool, alphabet: str = "") -> str:      # noqa: D401
        """Fingerspelling on or off. While it is on the pointer is left alone - you are spelling,
        not pointing, and a hand making letters would otherwise send the cursor across the screen."""
        from core import signs

        if not on:
            self.signing, self.speller = False, None
            return "Fingerspelling off - back to pointing."
        want = alphabet or "asl"
        try:
            from core.config import load_settings
            want = alphabet or str(load_settings().get("gestures.alphabet", "asl") or "asl")
        except Exception:
            pass
        try:
            book = signs.Alphabet.load(want)
        except Exception:
            have = ", ".join(signs.Alphabet.available()) or "none"
            return f"I don't have an alphabet called {want!r}. I have: {have}."
        self.speller = signs.Speller(book)
        self.signing = True
        self._away_since = 0.0
        return f"Fingerspelling in {book.name}. " + SIGNING_ON.split(". ", 1)[1]

    # ---- fingerspelling -------------------------------------------------------------------------

    SEND_AFTER = 3.2          # seconds of no hand, once something has been spelled, before sending

    def _spell(self, pts, now: float) -> None:
        """One frame of letters. A sentence goes to JARVIS when you take your hand out of shot."""
        if self.speller is None:
            return
        news = self.speller.feed(pts, now)
        if news.get("letter"):
            self.emit("gesture", f"{news['spelled']}")
        elif news.get("word"):
            self.emit("gesture", f"{news['word']}  ({self.speller.sentence()})")

        if pts is not None:
            self._away_since = 0.0
            return
        if self._away_since == 0.0:
            self._away_since = now
            return
        sentence = self.speller.sentence().strip()
        if sentence and now - self._away_since >= self.SEND_AFTER:
            self._away_since = 0.0
            self.speller.clear()
            self.emit("gesture", f"Spelled: {sentence}")
            self._fire_async(self.runner, sentence.lower())

    def _draw_spelling(self, frame, cv2, pts) -> None:
        """What you have spelled so far, on the preview, because you cannot hear me say it."""
        if self.speller is None:
            return
        held = ""
        shape = None
        try:
            from core.signs import shape_of
            shape = shape_of(pts) if pts is not None else None
        except Exception:
            shape = None
        if shape:
            guess, score = self.speller.alphabet.read(shape)
            if guess:
                held = f"{guess}  {int(score * 100)}%"
        height, width = frame.shape[:2]
        cv2.rectangle(frame, (0, height - 74), (width, height), (14, 10, 6), -1)
        cv2.putText(frame, self.speller.sentence()[-40:] or "...", (12, height - 40),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.8, (255, 210, 140), 2, cv2.LINE_AA)
        cv2.putText(frame, held, (12, height - 12),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.6, (180, 230, 255), 1, cv2.LINE_AA)

    # ---- actions ------------------------------------------------------------------------------

    def _scroll(self, up: bool, held: float):
        from core.oslayer import scroll_pixels
        lo, hi = self.scroll_px
        speed = lo + (hi - lo) * min(1.0, max(0.0, held) / self.ramp_secs)
        scroll_pixels(int(speed), up)

    def _fire_async(self, fn, *args):
        threading.Thread(target=fn, args=args, daemon=True).start()

    def _identify(self, frame_copy):
        """Name what you're holding up. PRIVACY: the photo never goes to your Pictures or anywhere
        permanent - it's written to a private (owner-only) temp folder, sent once to the vision model
        (Google Gemini) and deleted as soon as the answer comes back; the whole folder is wiped when
        hand control stops. Camera frames otherwise never leave memory, and the hand tracking itself
        runs on this computer."""
        path = None
        try:
            import cv2
            from core.vision import available, describe_image
            if not available():
                self.emit("gesture", "I need a vision key to name things (jarvis setkey gemini).")
                return
            fd, path = tempfile.mkstemp(suffix=".jpg", dir=self._private_dir())
            os.close(fd)
            cv2.imwrite(path, frame_copy, [cv2.IMWRITE_JPEG_QUALITY, 80])
            desc = describe_image(path, "What object is the person holding up to the camera? "
                                        "Answer in a short phrase.")
            if desc and not desc.startswith("("):
                self.emit("gesture", f"I see: {desc}  (photo sent to Gemini once, not saved)")
            else:
                self.emit("gesture", "I couldn't identify it (try again / better light). Photo not saved.")
        except Exception as exc:
            self.emit("gesture", f"Identify failed: {exc}")
        finally:
            if path:
                try:
                    os.remove(path)
                except OSError:
                    pass

    def _private_dir(self):
        if getattr(self, "_tmpdir", None) is None:
            self._tmpdir = tempfile.mkdtemp(prefix="jarvis-hand-")   # mode 0700: only you can read it
        return self._tmpdir

    def _wipe_private(self):
        d = getattr(self, "_tmpdir", None)
        if d:
            shutil.rmtree(d, ignore_errors=True)
            self._tmpdir = None

    def _perform(self, act, frame):
        from core import oslayer
        kind = act[0]
        if kind in ("move", "drag"):
            oslayer.mouse_event(kind, act[1], act[2])
        elif kind in ("down", "up"):
            pos = oslayer.mouse_position() or (0, 0)
            oslayer.mouse_event(kind, pos[0], pos[1], button=act[1], clicks=act[2] if kind == "down" else 1)
        elif kind == "scroll":
            oslayer.scroll_pixels(act[1], act[2])
        elif kind == "zoom":
            # cmd/ctrl and plus or minus: what nearly every app means by zoom, which a raw scroll
            # with a modifier held is not - on a Mac that zooms the whole screen instead.
            hold = "cmd" if oslayer.IS_MAC else "ctrl"
            oslayer.key_press("=" if act[1] > 0 else "-", [hold])
        elif kind == "identify":
            self._fire_async(self._identify, frame.copy())
        elif kind == "screenshot":
            self._fire_async(self.runner, "take a screenshot")
        elif kind == "type":
            oslayer.type_text(act[1])
        elif kind == "fix":                    # autocorrect: rub out the typo, type the word you meant
            for _ in range(act[1]):
                oslayer.key_press("backspace")
            oslayer.type_text(act[2])
            self.fixed = (act[2], time.time())
        elif kind == "key":
            oslayer.key_press({"back": "backspace", "enter": "return", "space": "space"}.get(act[1], act[1]))
        elif kind == "shortcut":
            from core.shortcuts import press
            self.emit("gesture", press(act[1]))
        elif kind == "keyboard":
            self.emit("gesture", "Keyboard up on screen. Pinch and drag through the letters to swipe a "
                                 "word (like your phone), or rest on a key to type it. Thumbs-up again "
                                 "to put it away." if act[1] else "Keyboard away.")
        elif kind == "stop":
            self._stop.set()

    # ---- loop ---------------------------------------------------------------------------------

    def _open_camera(self):
        try:
            import cv2
        except ImportError:
            self.error = "the camera library (opencv) isn't available"
            return None, None
        from core import oslayer
        if oslayer.request_camera_access() is False:
            self.error = "camera access is blocked (enable JARVIS/Python in System Settings > Privacy > Camera)"
            return cv2, None
        cap = cv2.VideoCapture(self.camera_index, oslayer.camera_backend(cv2))
        if not cap or not cap.isOpened():
            self.error = "couldn't open the webcam (is it in use by another app?)"
            if cap:
                cap.release()
            return cv2, None
        # 640x480 is plenty for hand tracking and far cheaper than the webcam's native 1080p.
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
        return cv2, cap

    def _read(self, cap, cv2):
        ok, frame = cap.read()
        if not ok:
            return None
        if frame.shape[1] > 720:   # the camera ignored the size request - shrink it ourselves
            frame = cv2.resize(frame, (640, int(frame.shape[0] * 640 / frame.shape[1])))
        return cv2.flip(frame, 1)  # mirror, so moving your hand right moves things right

    def _show(self, cv2, frame, gui):
        if not gui:
            time.sleep(0.005)
            return True
        try:
            cv2.imshow(_WINDOW, frame)
            if (cv2.waitKey(1) & 0xFF) == ord("q") or cv2.getWindowProperty(_WINDOW, cv2.WND_PROP_VISIBLE) < 1:
                return None      # closed -> stop
        except cv2.error:
            return False         # window died - keep going headless
        return True

    @staticmethod
    def _sweep_stale():
        """Remove private folders left by a crashed earlier session."""
        import glob
        for d in glob.glob(os.path.join(tempfile.gettempdir(), "jarvis-hand-*")):
            shutil.rmtree(d, ignore_errors=True)

    def _run(self):
        self._sweep_stale()
        cv2, cap = self._open_camera()
        if cap is None:
            return
        gui = True
        try:
            cv2.namedWindow(_WINDOW, cv2.WINDOW_NORMAL)
            cv2.resizeWindow(_WINDOW, 640, 480)
        except cv2.error:
            gui = False
            self.emit("gesture", "No preview window (headless OpenCV) - gestures still work; open palm to stop.")
        tracker = LandmarkTracker.create()
        diag = _Diag()
        try:
            if tracker:
                self._run_landmarks(cv2, cap, gui, tracker, diag)
            else:
                self._run_counts(cv2, cap, gui, diag)
        except Exception as exc:
            self.error = str(exc)
            diag.line(f"error: {exc}")
        finally:
            cap.release()
            try:
                cv2.destroyWindow(_WINDOW)
                cv2.waitKey(1)
            except Exception:
                pass
            self._wipe_private()   # nothing from the camera outlives the session
            diag.line("stopped")
            self.emit("gesture", "Hand control stopped - nothing from the camera was kept.")

    def _run_landmarks(self, cv2, cap, gui, tracker, diag):
        from core import oslayer
        allowed = oslayer.can_control_mouse(request=True)
        diag.line(f"mode=landmarks screen={oslayer.screen_size()} mouse_allowed={allowed}")
        if allowed is False:
            self.emit("gesture", "I can see your hand, but macOS isn't letting me move the pointer yet: allow "
                                 "JARVIS in System Settings > Privacy & Security > Accessibility, then restart "
                                 "hand control.")
        self.emit("gesture", "Hand control on - point to move, pinch to click, open-then-close to grab, "
                             "two fingers to scroll, flick 3 fingers for tabs, thumbs-up for the keyboard, "
                             "hold an open palm to stop. Say or type 'start fingerspelling' to spell to "
                             "me instead of pointing.")
        try:
            from core.config import load_settings
            settings = load_settings()
            speed = float(settings.get("gestures.pointer_speed", 1.0) or 1.0)
            mode = str(settings.get("gestures.pointer_mode", "relative") or "relative")
        except Exception:
            speed, mode = 1.0, "relative"
        hand = HandInterpreter(oslayer.screen_size(), speed, mode)
        self._hand = hand              # so a typed/spoken command can open the keyboard
        from core.overlay import KeyboardOverlay
        overlay, floating = KeyboardOverlay(), False
        both = TwoHands()
        kb_shown = False
        diag.line(f"pointer_speed={speed} mode={hand.mode} gain={hand.gain:.0f}")
        while not self._stop.is_set():
            frame = self._read(cap, cv2)
            if frame is None:
                time.sleep(0.01)
                continue
            now = time.time()
            seen = tracker.detect_all(frame, cv2)
            pts = seen[0]["points"] if seen else None
            world = seen[0]["world"] if seen else None
            for act in both.update([h["points"] for h in seen], now):
                self._perform(act, frame)
            if self.signing:
                self._spell([h["points"] for h in seen] or None, now)
                if gui:
                    self._draw_spelling(frame, cv2, pts)
                    self._draw_landmarks(frame, cv2, hand, pts)
                diag.frame(now, pts is not None, "spelling", [])
                if self._show(cv2, frame, gui) is None:
                    break
                continue                      # spelling, not pointing: the cursor is left alone
            acts = hand.update(pts, now, world)
            if (hand.keyboard is not None) != kb_shown:
                kb_shown = hand.keyboard is not None
                # Its own floating window, over every app: the preview goes behind the moment you
                # click somewhere, so it can't be what you type on.
                floating = overlay.show(Keyboard.layout()) if kb_shown else (overlay.hide(), False)[1]
                if kb_shown:
                    self._fire_async(_warm_autocorrect)   # load the word list off the camera thread
                diag.line(f"keyboard={kb_shown} floating={floating}")
                if gui and not floating:    # no floating window here: enlarge the preview instead
                    try:
                        cv2.resizeWindow(_WINDOW, 1000, 750) if kb_shown else cv2.resizeWindow(_WINDOW, 640, 480)
                        cv2.setWindowProperty(_WINDOW, cv2.WND_PROP_TOPMOST, 1 if kb_shown else 0)
                    except cv2.error:
                        pass
            if floating and kb_shown:
                kb = hand.keyboard
                note = f"fixed: {self.fixed[0]}" if now - self.fixed[1] < 3.5 else ""
                kx0, ky0, kx1, ky1 = Keyboard.AREA
                trail = [((px - kx0) / (kx1 - kx0), (py - ky0) / (ky1 - ky0))
                         for px, py in kb.path[-80:]]          # the swipe, in keyboard coordinates
                overlay.update(Keyboard.layout(), kb.key, kb.progress(now), kb.word, note,
                               trail, kb.suggestions)
            for act in acts:
                self._perform(act, frame)
            diag.frame(now, pts is not None, hand.pose, acts)
            if gui:
                self._draw_landmarks(frame, cv2, hand, pts)
            shown = self._show(cv2, frame, gui)
            if shown is None:
                break
            gui = gui and shown
        overlay.hide()
        for act in hand.update(None, time.time()):   # release anything still held
            self._perform(act, None)

    def _draw_landmarks(self, frame, cv2, hand, pts):
        h, w = frame.shape[:2]
        if hand.mode == "absolute":
            x0, y0, x1, y1 = hand.BOX
            cv2.rectangle(frame, (int(x0 * w), int(y0 * h)), (int(x1 * w), int(y1 * h)), (90, 90, 90), 1)
        colour = {"pointer": (0, 255, 0), "click / drag": (0, 140, 255), "right-click": (255, 0, 200)}.get(
            hand.label, (255, 200, 0) if hand.label.startswith("scroll") else (0, 200, 200))
        for x, y in pts or ():
            cv2.circle(frame, (int(x * w), int(y * h)), 3, colour, -1)
        if pts:
            tip = pts[hand._track_idx]
            cv2.circle(frame, (int(tip[0] * w), int(tip[1] * h)), 8, colour, 2)   # the tracked point
        if hand.keyboard is not None:
            self._draw_keyboard(frame, cv2, hand.keyboard)
        cv2.putText(frame, hand.label or ("no hand" if not pts else hand.pose), (12, 34),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.9, colour, 2)
        cv2.putText(frame, "point=move (hand anywhere - drop it to re-centre)  pinch=click/drag  "
                           "open-then-close=grab  fold index+thumb-middle=right  2=scroll  3=identify  "
                           "4=shot  hold palm=stop",
                    (8, h - 12), cv2.FONT_HERSHEY_SIMPLEX, 0.36, (220, 220, 220), 1)

    @staticmethod
    def _draw_keyboard(frame, cv2, kb):
        h, w = frame.shape[:2]
        x0, y0, x1, y1 = (int(v * n) for v, n in zip(Keyboard.AREA, (w, h, w, h)))
        overlay = frame.copy()
        cv2.rectangle(overlay, (x0, y0), (x1, y1), (20, 20, 20), -1)
        cv2.addWeighted(overlay, 0.55, frame, 0.45, 0, frame)
        rows = list(Keyboard.ROWS) + [None]
        rh = (y1 - y0) / len(rows)
        for r, letters in enumerate(rows):
            keys = list(letters) if letters else list(Keyboard.EXTRA)
            kw = (x1 - x0) / len(keys)
            for c, key in enumerate(keys):
                kx, ky = int(x0 + c * kw), int(y0 + r * rh)
                on = (kb.key == key)
                cv2.rectangle(frame, (kx + 2, ky + 2), (int(kx + kw) - 2, int(ky + rh) - 2),
                              (0, 220, 120) if on else (90, 90, 90), -1 if on else 1)
                label = {"back": "<-", "enter": "|", "space": "____", "done": "done"}.get(key, key.upper())
                cv2.putText(frame, label, (kx + 8, int(ky + rh * 0.7)), cv2.FONT_HERSHEY_SIMPLEX,
                            0.5 if len(label) > 2 else 0.7, (10, 10, 10) if on else (230, 230, 230), 2)

    def _run_counts(self, cv2, cap, gui, diag):
        """Skin-colour fallback: count fingers in a box; 1/2 = scroll down/up, 3 identify, 4 screenshot."""
        import numpy as np
        diag.line("mode=skin-colour")
        self.emit("gesture", "Hand control on (basic mode - install mediapipe for pointer control): keep your "
                             "hand in the box; 1 finger = scroll down, 2 = up, 3 identify, 4 screenshot, "
                             "open palm = stop.")
        recent = collections.deque(maxlen=self.vote_frames)
        current, since, next_fire = 0, time.time(), 0.0
        while not self._stop.is_set():
            frame = self._read(cap, cv2)
            if frame is None:
                time.sleep(0.01)
                continue
            h, w = frame.shape[:2]
            x0, y0, x1, y1 = int(w * 0.55), int(h * 0.10), w - 10, int(h * 0.65)
            recent.append(count_fingers(frame[y0:y1, x0:x1], cv2, np))
            top, votes = collections.Counter(recent).most_common(1)[0]
            count = top if votes * 2 > len(recent) else current
            now = time.time()
            if count != current:
                current, since = count, now
            held = now - since
            label, acts = None, []
            if count >= 5 and held >= self.hold_action:
                self._stop.set()
            elif count in (1, 2) and held >= self.hold_scroll:
                label = "scroll down" if count == 1 else "scroll up"
                self._scroll(up=(count == 2), held=held - self.hold_scroll)
                acts.append(("scroll",))
            elif count == 3 and held >= self.hold_action and now >= next_fire:
                label = "identify"
                self._fire_async(self._identify, frame.copy())
                next_fire = now + self.cooldown
            elif count == 4 and held >= self.hold_action and now >= next_fire:
                label = "screenshot"
                self._fire_async(self.runner, "take a screenshot")
                next_fire = now + self.cooldown
            diag.frame(now, count > 0, str(count), acts)
            if gui:
                ready = count and held >= (self.hold_scroll if count in (1, 2) else self.hold_action)
                colour = (0, 255, 0) if ready else (0, 180, 180)
                cv2.rectangle(frame, (x0, y0), (x1, y1), colour, 2)
                cv2.putText(frame, f"Fingers: {count}", (12, 34), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (0, 255, 0), 2)
                if label:
                    cv2.putText(frame, label, (12, 74), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 200, 255), 2)
            shown = self._show(cv2, frame, gui)
            if shown is None:
                break
            gui = gui and shown


def count_fingers(roi, cv2, np) -> int:
    """Extended-finger count (0-5) for a hand in the ROI, via skin mask + convex-hull defects."""
    if roi is None or getattr(roi, "size", 0) == 0:
        return 0
    ycrcb = cv2.cvtColor(roi, cv2.COLOR_BGR2YCrCb)
    mask = cv2.inRange(ycrcb, (0, 133, 77), (255, 173, 127))
    mask = cv2.GaussianBlur(mask, (5, 5), 0)
    _, mask = cv2.threshold(mask, 50, 255, cv2.THRESH_BINARY)
    contours = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]
    if not contours:
        return 0
    hand = max(contours, key=cv2.contourArea)
    area = cv2.contourArea(hand)
    if area < 3000:
        return 0
    hull = cv2.convexHull(hand, returnPoints=False)
    if hull is None or len(hull) < 4:
        return 0
    try:
        defects = cv2.convexityDefects(hand, hull)
    except cv2.error:
        return 0
    if defects is None:
        return 0
    gaps = 0
    for i in range(defects.shape[0]):
        s, e, f, depth = defects[i, 0]
        start, end, far = hand[s][0], hand[e][0], hand[f][0]
        a = math.dist(start, end)
        b = math.dist(start, far)
        c = math.dist(end, far)
        if b * c == 0:
            continue
        angle = math.acos(max(-1.0, min(1.0, (b * b + c * c - a * a) / (2 * b * c))))
        if angle <= math.pi / 2 and depth > 10000:
            gaps += 1
    if gaps > 0:
        return min(gaps + 1, 5)
    return 1 if area > 6000 else 0


# ---- module-level singleton -------------------------------------------------------------------

_ON_MSG = ("Hand control is ON - watch the webcam window.\n"
           "  point = move the pointer      pinch thumb+index = click (twice = double-click, hold = drag)\n"
           "  open your palm then close it = grab and drag; open again to drop\n"
           "  fold your index + touch thumb to middle = right-click     two fingers = scroll\n"
           "  flick 3 fingers: left/right = previous/next tab, up = switch app, down = close tab\n"
           "  flick 4 fingers left/right = desktops;  hold 3 = identify;  hold 4 = screenshot\n"
           "  thumbs-up = the on-screen keyboard pops up: pinch+drag to swipe words, or rest on a key\n"
           "  hold an open palm = stop (or say 'stop watching my hands').")


class _ProcessController:
    """Runs the camera loop in a child process (macOS: the preview window needs a main thread) and
    relays its JSON-line events: {"emit": text} -> emit, {"run": command} -> runner."""

    def __init__(self, runner, emit, camera_index):
        self.runner = runner or (lambda cmd: None)
        self.emit = emit or (lambda *a: None)
        self.error = None
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        self.proc = subprocess.Popen([sys.executable, "-m", "core.gestures", str(camera_index)], cwd=root,
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                     text=True, bufsize=1)
        self._reader = threading.Thread(target=self._read, daemon=True)
        self._reader.start()

    def _read(self):
        for line in self.proc.stdout:
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            if "error" in msg:
                self.error = msg["error"]
            elif "run" in msg:
                threading.Thread(target=self.runner, args=(msg["run"],), daemon=True).start()
            elif "emit" in msg:
                self.emit("gesture", msg["emit"])

    def running(self):
        return self.proc.poll() is None

    def command(self, text: str) -> str:
        try:
            self.proc.stdin.write(text.strip() + "\n")
            self.proc.stdin.flush()
        except (OSError, ValueError):
            return "I couldn't reach the camera window."
        on = "off" not in text and "stop" not in text
        if "sign" in text or "spell" in text:
            return (SIGNING_ON if on else "Fingerspelling off.")
        return ("Keyboard's up on screen - point at a letter and rest on it." if on
                else "Keyboard away.")

    def stop(self):
        if self.running():
            self.proc.terminate()


SIGNING_ON = ("Fingerspelling on. Hold each letter still for a moment, drop your hand between "
              "letters, and rest it out of shot when you have finished the sentence - I will take "
              "it from there. Say 'stop signing' when you are done.")


def start_signing(runner, emit=None, camera_index=0, alphabet: str = "") -> str:
    """Fingerspelling on its own: the camera watches for letters and the pointer is left alone.

    Its own command rather than a corner of hand control, because it is its own thing - somebody
    spelling to their computer is not somebody who also wants their cursor to follow their hand."""
    global _ACTIVE
    started = ""
    with _LOCK:
        running = _ACTIVE is not None and _ACTIVE.running()
    if not running:
        started = start(runner, emit, camera_index)
        if "Couldn't start" in started:
            return started.replace("hand control", "the camera")
    for _ in range(40):                       # the camera loop takes a moment to be ready
        answer = command("sign on " + alphabet if alphabet else "sign on")
        if "still starting" not in answer:
            return answer
        time.sleep(0.25)
    return "The camera didn't come up in time - try again in a moment."


def start(runner, emit=None, camera_index=0) -> str:
    global _ACTIVE
    with _LOCK:
        if _ACTIVE is not None and _ACTIVE.running():
            return "Hand control is already on. Show an open palm (or say 'stop watching my hands')."
        if sys.platform == "darwin":
            _ACTIVE = _ProcessController(runner, emit, camera_index)
        else:
            _ACTIVE = GestureController(runner, emit, camera_index)
            _ACTIVE.start()
    deadline = time.time() + 2.5   # the camera takes a moment to open; catch an early failure
    while time.time() < deadline and _ACTIVE.running() and not _ACTIVE.error:
        time.sleep(0.1)
    if _ACTIVE.error:
        return f"Couldn't start hand control: {_ACTIVE.error}"
    if not _ACTIVE.running():
        return "Couldn't start hand control: the camera loop exited straight away."
    return _ON_MSG


def command(text: str) -> str:
    """Send a command to a running hand-control session ('keyboard on' / 'keyboard off')."""
    with _LOCK:
        if _ACTIVE is None or not _ACTIVE.running():
            return "Hand control isn't running - say 'watch my hands' first."
        return _ACTIVE.command(text)


def stop() -> str:
    with _LOCK:
        if _ACTIVE is not None and _ACTIVE.running():
            _ACTIVE.stop()
            return "Stopping hand control."
    return "Hand control isn't running."


def running() -> bool:
    with _LOCK:
        return _ACTIVE is not None and _ACTIVE.running()


def _child_main(camera_index: int = 0) -> None:
    """`python -m core.gestures`: the camera loop on this process's main thread, events as JSON lines."""
    def out(**msg):
        try:
            print(json.dumps(msg), flush=True)
        except (BrokenPipeError, ValueError):
            os._exit(0)   # the panel went away - stop

    ctl = GestureController(lambda cmd: out(run=cmd), lambda _kind, text: out(emit=text), camera_index)

    def read_commands():
        for line in sys.stdin:                  # the panel sends "keyboard on" / "keyboard off"
            ctl.command(line.strip())
    threading.Thread(target=read_commands, daemon=True).start()
    import signal
    # JARVIS stops us with SIGTERM: stop the loop cleanly so the camera is released and the private
    # temp folder is wiped (the default SIGTERM would kill us before any cleanup ran).
    signal.signal(signal.SIGTERM, lambda *_: ctl.stop())
    ctl._run()
    if ctl.error:
        out(error=ctl.error)


if __name__ == "__main__":
    _child_main(int(sys.argv[1]) if len(sys.argv) > 1 else 0)
