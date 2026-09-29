"""Fingerspelling: hand shapes read as letters.

The hands here are built rather than filmed - 21 points placed where MediaPipe would put them for a
described shape - so every rule in the recogniser can be checked without a camera, a dataset or a
volunteer. What this cannot tell you is how it copes with a real hand at an angle in bad light; that
is what the alphabet's own note about M, N and T is for.
"""
import math
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.signs import Alphabet, Speller, pair_shape, shape_of  # noqa: E402

WRIST = (0.50, 0.90)
S = 0.20                     # palm: wrist -> middle MCP
MCP_Y = 0.70
MCP_X = {"index": 0.44, "middle": 0.50, "ring": 0.56, "pinky": 0.62}
THUMB_MCP = (0.40, 0.78)
THUMB = {"up": (0.40, 0.62), "out": (0.26, 0.72), "across": (0.53, 0.67), "tucked": (0.46, 0.76)}
REACH = {"up": -0.22, "half": -0.14, "curled": 0.06}


def hand(index="curled", middle="curled", ring="curled", pinky="curled", thumb="tucked",
         touch=(), spread="together", point="up", nearest=None, crossed=False,
         thumb_place="behind"):
    wide = 0.13 if spread == "wide" else 0.0
    order = ("index", "middle", "ring", "pinky")
    states = dict(zip(order, (index, middle, ring, pinky)))
    tips, pips, mcps = {}, {}, {}
    for i, finger in enumerate(order):
        # only the fingers that are OUT fan apart; a folded one stays over its own knuckle
        x = MCP_X[finger] + ((i - 1.5) * wide if states[finger] != "curled" else 0.0)
        y = MCP_Y + REACH[states[finger]]
        tips[finger] = (x, y)
        mcps[finger] = (MCP_X[finger], MCP_Y)
        pips[finger] = ((MCP_X[finger] + x) / 2, (MCP_Y + y) / 2)

    thumb_tip = THUMB[thumb]
    for pair in touch:                       # a touch overrides where the thumb ends up
        a, b = pair.split("-")
        if a == "thumb":
            tx, ty = tips[b]
            thumb_tip = (tx + 0.02, ty + 0.02)
        elif b == "thumb":
            tx, ty = tips[a]
            thumb_tip = (tx + 0.02, ty + 0.02)
        else:                                 # two fingers touching, e.g. R
            ax, ay = tips[a]
            tips[b] = (ax + 0.02, ay)

    if nearest:                               # the thumb tucked under one particular finger
        tx, ty = tips[nearest]
        lift = -0.055 if thumb_place == "beyond" else 0.015   # T pokes up between the fingers
        thumb_tip = (tx + 0.015, ty + lift)
    if crossed:                               # the index taken over the middle, towards the pinky
        mx, my = tips["middle"]
        tips["index"] = (mx + 0.03, my - 0.01)

    points = [None] * 21
    points[0] = WRIST
    points[1] = THUMB_MCP
    points[2] = ((THUMB_MCP[0] + thumb_tip[0]) / 2, (THUMB_MCP[1] + thumb_tip[1]) / 2)
    points[3] = points[2]
    points[4] = thumb_tip
    for base, finger in ((5, "index"), (9, "middle"), (13, "ring"), (17, "pinky")):
        points[base] = mcps[finger]
        points[base + 1] = pips[finger]
        points[base + 2] = pips[finger]
        points[base + 3] = tips[finger]

    if point in ("side", "down"):             # turn the whole hand about the wrist
        import math
        angle = math.radians(90 if point == "side" else 180)
        cos, sin = math.cos(angle), math.sin(angle)
        def spin(p):
            dx, dy = p[0] - WRIST[0], p[1] - WRIST[1]
            return (WRIST[0] + dx * cos - dy * sin, WRIST[1] + dx * sin + dy * cos)
        points = [WRIST] + [spin(p) for p in points[1:]]
    return points


def for_letter(spec):
    """The hand somebody makes when they mean this letter, as the alphabet describes it."""
    kw = {f: spec.get(f, "curled") for f in ("index", "middle", "ring", "pinky")}
    kw.update(thumb=spec.get("thumb", "tucked"), touch=tuple(spec.get("touching", ())),
              spread=spec.get("spread", "together"), point=spec.get("point", "up"),
              nearest=spec.get("nearest"), crossed=bool(spec.get("crossed")),
              thumb_place=spec.get("thumb_place", "behind"))
    return hand(**kw)


class AlphabetTests(unittest.TestCase):
    def setUp(self):
        self.asl = Alphabet.load("asl")

    def test_the_whole_alphabet_is_there(self):
        self.assertEqual(len(self.asl.letters), 26)
        self.assertEqual(sorted(self.asl.letters), [chr(c) for c in range(ord("A"), ord("Z") + 1)])
        self.assertEqual(self.asl.hands, 1)

    def test_every_letter_reads_back_as_itself(self):
        """Every shape the alphabet describes must come back as the letter it describes."""
        twin = {"J": "I", "Z": "D"}            # movements, not shapes: they share one
        for letter, spec in self.asl.letters.items():
            with self.subTest(letter=letter):
                got, score = self.asl.read(shape_of(for_letter(spec)))
                self.assertEqual(got, twin.get(letter, letter))
                self.assertEqual(score, 1.0)

    def test_the_letters_that_are_movements_say_so(self):
        self.assertEqual(sorted(l for l in self.asl.letters if self.asl.needs_motion(l)),
                         ["J", "Z"])
        self.assertEqual(self.asl.needs_motion("A"), "")

    def test_alphabets_are_files_that_can_be_listed(self):
        self.assertIn("asl", Alphabet.available())

    def test_an_empty_hand_is_no_letter(self):
        self.assertEqual(self.asl.read({}), ("", 0.0))
        self.assertEqual(shape_of([]), {})
        self.assertEqual(shape_of([(0.5, 0.5)] * 12), {})    # not enough points to be a hand


class SeenFromAnywhereTests(unittest.TestCase):
    """A letter is the same letter near the camera, far from it, and with your wrist at an angle."""

    def setUp(self):
        self.asl = Alphabet.load("asl")

    def scaled(self, points, factor):
        cx, cy = points[0]
        return [(cx + (x - cx) * factor, cy + (y - cy) * factor) for x, y in points]

    def tilted(self, points, degrees):
        cx, cy = points[0]
        a = math.radians(degrees)
        return [(cx + (x - cx) * math.cos(a) - (y - cy) * math.sin(a),
                 cy + (x - cx) * math.sin(a) + (y - cy) * math.cos(a)) for x, y in points]

    def test_a_smaller_or_larger_hand_is_the_same_letter(self):
        for letter in ("A", "B", "L", "V", "Y"):
            base = for_letter(self.asl.letters[letter])
            for factor in (0.4, 0.7, 1.6, 2.5):
                with self.subTest(letter=letter, factor=factor):
                    self.assertEqual(self.asl.read(shape_of(self.scaled(base, factor)))[0], letter)

    def test_a_tilted_wrist_is_the_same_letter(self):
        for letter in ("A", "B", "L", "V", "Y"):
            base = for_letter(self.asl.letters[letter])
            for degrees in (-25, -12, 12, 25):
                with self.subTest(letter=letter, degrees=degrees):
                    self.assertEqual(self.asl.read(shape_of(self.tilted(base, degrees)))[0], letter)


class SpellingTests(unittest.TestCase):
    def setUp(self):
        self.asl = Alphabet.load("asl")
        self.speller = Speller(self.asl, hold=0.3, gap=0.8)
        self.shapes = {l: for_letter(s) for l, s in self.asl.letters.items()}

    def hold(self, letter, seconds, start=0.0, step=0.1):
        """Hold a shape still, the way a person does. Returns everything that came back."""
        out, t = [], start
        while t < start + seconds:
            out.append((round(t, 2), self.speller.feed(self.shapes[letter], t)))
            t += step
        return out

    def test_a_shape_held_long_enough_becomes_a_letter(self):
        got = [r for _, r in self.hold("A", 0.6) if "letter" in r]
        self.assertEqual([r["letter"] for r in got], ["A"])

    def test_a_shape_passed_through_is_not_taken(self):
        """You go through half the alphabet on the way to the letter you meant."""
        self.assertEqual([r for _, r in self.hold("B", 0.2) if "letter" in r], [])

    def test_the_same_letter_twice_needs_letting_go_of(self):
        self.hold("L", 0.6)
        self.hold("L", 0.6, start=1.0)                       # still holding: one L
        self.assertEqual(self.speller.spelled(), "L")
        self.speller.feed(None, 2.0)                         # hand away and back
        self.hold("L", 0.6, start=2.1)
        self.assertEqual(self.speller.spelled(), "LL")

    def test_letters_build_a_word_and_a_gap_ends_it(self):
        for i, letter in enumerate("HELO"):
            self.hold(letter, 0.5, start=i * 1.0)
            self.speller.feed(None, i * 1.0 + 0.6)           # a moment between letters
        self.assertEqual(self.speller.spelled(), "HELO")
        done = self.speller.feed(None, 10.0)
        self.assertEqual(done.get("word"), "HELO")
        self.assertEqual(self.speller.words, ["HELO"])
        self.assertEqual(self.speller.spelled(), "")

    def test_two_words_make_a_sentence(self):
        """The gap is measured from when the hand went away, so it takes a later frame to notice."""
        self.hold("A", 0.5)
        self.speller.feed(None, 5.0)                 # the hand goes
        self.speller.feed(None, 6.0)                 # and a second later the word is finished
        self.hold("B", 0.5, start=7.0)
        self.speller.feed(None, 12.0)
        self.speller.feed(None, 13.0)
        self.assertEqual(self.speller.words, ["A", "B"])
        self.assertEqual(self.speller.sentence(), "A B")

    def test_holding_reports_progress_so_the_screen_can_show_it(self):
        held = [r for _, r in self.hold("V", 0.25) if "holding" in r]
        self.assertTrue(held)
        self.assertEqual(held[-1]["holding"], "V")
        self.assertGreater(held[-1]["for"], 0)

    def test_nothing_at_all_is_reported_as_nothing(self):
        self.assertEqual(self.speller.feed(None, 0.0), {})
        self.assertEqual(self.speller.feed([], 0.1), {})

    def test_a_clean_slate_forgets_the_lot(self):
        self.hold("A", 0.5)
        self.speller.clear()
        self.assertEqual(self.speller.spelled(), "")
        self.assertEqual(self.speller.sentence(), "")


class HandControlTests(unittest.TestCase):
    """Turning it on, and what happens to a sentence once it has been spelled."""

    def controller(self):
        from core.gestures import GestureController

        self.ran = []
        control = GestureController(runner=lambda text: self.ran.append(text))
        control._fire_async = lambda fn, *args: fn(*args)      # no threads in a test
        self.said = []
        control.emit = lambda stage, text: self.said.append(text)
        control._hand = object()                               # as if the camera were already up
        return control

    def test_turning_it_on_and_off(self):
        control = self.controller()
        answer = control.set_signing(True)
        self.assertTrue(control.signing)
        self.assertIn("ASL", answer)
        self.assertEqual(control.set_signing(False), "Fingerspelling off - back to pointing.")
        self.assertFalse(control.signing)
        self.assertIsNone(control.speller)

    def test_an_alphabet_we_do_not_have_says_which_we_do(self):
        control = self.controller()
        answer = control.set_signing(True, alphabet="klingon")
        self.assertIn("asl", answer)
        self.assertFalse(control.signing)

    def test_a_spoken_or_typed_command_reaches_it(self):
        control = self.controller()
        self.assertIn("Fingerspelling", control.command("sign on"))
        self.assertTrue(control.signing)
        self.assertIn("off", control.command("stop signing"))
        self.assertFalse(control.signing)

    def test_what_you_spell_is_run_once_you_take_your_hand_away(self):
        control = self.controller()
        control.set_signing(True)
        shapes = {l: for_letter(sp) for l, sp in control.speller.alphabet.letters.items()}
        t = 0.0
        for letter in "HI":
            for _ in range(8):                      # hold it still
                control._spell(shapes[letter], t)
                t += 0.1
            for _ in range(8):                      # and drop your hand between letters
                control._spell(None, t)
                t += 0.1
        self.assertEqual(self.ran, [])              # nothing sent while you are still spelling
        for _ in range(30):                         # hand out of shot: that is the full stop
            control._spell(None, t)
            t += 0.2
        self.assertEqual(self.ran, ["hi"])
        self.assertEqual(control.speller.sentence(), "")

    def test_an_empty_hand_alone_sends_nothing(self):
        control = self.controller()
        control.set_signing(True)
        for i in range(40):
            control._spell(None, i * 0.2)
        self.assertEqual(self.ran, [])


class MovingLetterTests(unittest.TestCase):
    """J and Z are the same shapes as I and D with a movement drawn in the air."""

    def setUp(self):
        self.asl = Alphabet.load("asl")
        self.speller = Speller(self.asl, hold=0.25)
        self.clock = 0.0

    def setUpClock(self):
        self.clock = 0.0

    def drag(self, letter, path, step=0.06, settle=8):
        """Hold a letter's shape while the hand travels, then stop - the way anybody draws a letter.

        The pause matters: a J is an I all the way through the drawing of it, so the letter is only
        taken once the hand has stopped moving."""
        base = for_letter(self.asl.letters[letter])
        out = []
        for dx, dy in list(path) + [path[-1] if path else (0.0, 0.0)] * settle:
            moved = [(x + dx, y + dy) for x, y in base]
            out.append(self.speller.feed(moved, self.clock))
            self.clock += step
        return out

    def still(self, letter, frames=8):
        return self.drag(letter, [(0.0, 0.0)] * frames, settle=0)

    def test_held_still_the_shapes_are_i_and_d(self):
        self.assertEqual([r["letter"] for r in self.still("I") if "letter" in r], ["I"])
        self.speller.clear()
        self.assertEqual([r["letter"] for r in self.still("D") if "letter" in r], ["D"])

    def test_a_hook_drawn_with_the_pinky_is_a_j(self):
        down = [(0.0, n * 0.05) for n in range(8)]          # straight down
        away = [(-n * 0.05, 0.35) for n in range(1, 7)]     # then off to the side: the tail
        got = [r["letter"] for r in self.drag("I", down + away) if "letter" in r]
        self.assertEqual(got, ["J"])

    def test_a_zigzag_drawn_with_the_index_is_a_z(self):
        across = []
        for leg, direction in enumerate((1, -1, 1)):
            for n in range(6):
                across.append((direction * n * 0.06 + leg * 0.0, leg * 0.12))
        got = [r["letter"] for r in self.drag("D", across) if "letter" in r]
        self.assertEqual(got, ["Z"])

    def test_a_small_wobble_is_not_a_movement(self):
        wobble = [(0.004 * (1 if n % 2 else -1), 0.0) for n in range(10)]
        got = [r["letter"] for r in self.drag("I", wobble) if "letter" in r]
        self.assertEqual(got, ["I"])

    def test_the_path_is_forgotten_after_a_letter(self):
        """Otherwise the J you just drew turns the next letter into another J."""
        self.drag("I", [(0.0, n * 0.05) for n in range(8)] + [(-n * 0.05, 0.35) for n in range(1, 7)])
        self.assertEqual(self.speller.letters, ["J"])
        # hold the same shape again, without drawing: it must be an I, not a second J
        self.assertEqual([r["letter"] for r in self.still("I") if "letter" in r], ["I"])
        self.assertEqual(self.speller.spelled(), "JI")

    def test_the_hand_leaving_forgets_the_path(self):
        self.drag("I", [(0.0, n * 0.05) for n in range(6)])
        self.speller.feed(None, self.clock + 9.0)
        self.assertEqual(self.speller.trail.path, [])

    def test_a_movement_measured_in_palm_widths(self):
        """The same J drawn by a small hand far from the camera."""
        from core.signs import Trail

        trail = Trail()
        for n in range(10):
            trail.add((0.5, 0.5 + n * 0.02), 0.05, n * 0.05)
        self.assertGreater(trail.travelled(), Trail.MOVED)


class TwoHandedTests(unittest.TestCase):
    """BSL: the flat hand is half the letter, and which finger you touch is the other half."""

    def setUp(self):
        self.bsl = Alphabet.load("bsl")

    def flat(self, at=0.0):
        """A flat open hand, shifted sideways, to be touched."""
        points = hand(index="up", middle="up", ring="up", pinky="up", thumb="out")
        return [(x + at, y) for x, y in points]

    def pointing_at(self, finger):
        """A hand with one finger out, its tip on that finger of the flat hand."""
        from core.signs import TIPS

        passive = self.flat(0.45)
        target = passive[TIPS[finger]]
        active = hand(index="up")
        tip = active[TIPS["index"]]
        shift = (target[0] - tip[0], target[1] - tip[1])
        return [active_point for active_point in
                [(x + shift[0], y + shift[1]) for x, y in active]], passive

    def test_the_five_vowels_are_the_five_fingers(self):
        for finger, letter in (("thumb", "A"), ("index", "E"), ("middle", "I"),
                               ("ring", "O"), ("pinky", "U")):
            with self.subTest(letter=letter):
                active, passive = self.pointing_at(finger)
                got, score = self.bsl.read(pair_shape([active, passive]))
                self.assertEqual(got, letter)
                self.assertEqual(score, 1.0)

    def test_one_hand_is_not_enough_for_a_two_handed_alphabet(self):
        self.assertEqual(pair_shape([hand(index="up")]), {})
        self.assertEqual(self.bsl.read(pair_shape([hand(index="up")])), ("", 0.0))

    def test_the_pointing_hand_is_worked_out_not_assumed(self):
        """Left-handed people spell with the other hand, and it is still the same letter."""
        active, passive = self.pointing_at("middle")
        one = self.bsl.read(pair_shape([active, passive]))
        other = self.bsl.read(pair_shape([passive, active]))    # handed over in the other order
        self.assertEqual(one[0], "I")
        self.assertEqual(other[0], "I")

    def test_hands_not_touching_is_not_a_vowel(self):
        far = [(x + 3.0, y) for x, y in hand(index="up")]
        shape = pair_shape([far, self.flat()])
        self.assertEqual(shape["contact"], "")
        self.assertNotIn(self.bsl.read(shape)[0], ("A", "E", "I", "O", "U"))

    def test_the_alphabet_says_what_it_does_not_cover(self):
        """Most BSL consonants cannot be told from landmarks alone, and the file says so."""
        self.assertIn("NOT described", self.bsl.note)
        self.assertLess(len(self.bsl.letters), 26)

    def test_a_speller_feeds_both_hands_to_a_two_handed_alphabet(self):
        speller = Speller(self.bsl, hold=0.2)
        active, passive = self.pointing_at("thumb")
        out = [speller.feed([active, passive], t / 10) for t in range(6)]
        self.assertEqual([r["letter"] for r in out if "letter" in r], ["A"])

    def test_a_one_handed_alphabet_still_takes_one_hand(self):
        speller = Speller(Alphabet.load("asl"), hold=0.2)
        shape = for_letter(speller.alphabet.letters["L"])
        out = [speller.feed(shape, t / 10) for t in range(6)]
        self.assertEqual([r["letter"] for r in out if "letter" in r], ["L"])


if __name__ == "__main__":
    unittest.main()
