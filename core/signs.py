"""Fingerspelling: hand shapes read as letters, so JARVIS can be talked to without a voice.

What this is, precisely, because the difference matters. This reads FINGERSPELLING - the manual
alphabet - from hand landmarks. It is not sign language translation. A sign language is a language:
it has grammar in space, it inflects with the face, it moves the torso, it carries meaning in how
two hands relate over time. Translating one is a research problem that nobody has solved in general,
and there are more than three hundred of them. What is solved, and useful, and honest, is the
alphabet: hold a shape, get a letter, spell a word, and JARVIS does what you asked.

Alphabets are data rather than code (data/alphabets/*.json), because the manual alphabets of the
world differ completely - ASL spells with one hand, BSL and ISL with two - and a new one should be a
file somebody writes, not a patch somebody merges.

Nothing here touches a camera, an OS or a model: it takes 21 landmarks and gives back a letter, so
every rule in it can be tested.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent / "data" / "alphabets"

# MediaPipe's 21 points, by name.
WRIST = 0
TIPS = {"thumb": 4, "index": 8, "middle": 12, "ring": 16, "pinky": 20}
PIPS = {"thumb": 2, "index": 6, "middle": 10, "ring": 14, "pinky": 18}
MCPS = {"thumb": 1, "index": 5, "middle": 9, "ring": 13, "pinky": 17}
FINGERS = ("index", "middle", "ring", "pinky")

HOLD = 0.45          # seconds a shape must be held before it counts as a letter
CONFIDENCE = 0.82    # how much of a letter's description must be satisfied
GAP = 1.8            # seconds of no letter before a word is finished

# People pause between letters as well as between words - dropping the hand is how you spell the
# same letter twice - so the gap that ends a word has to be longer than the gap inside one.


def _dist(a, b) -> float:
    return math.dist(a[:2], b[:2])


def _palm(points) -> float:
    """The hand's own scale, so a hand near the camera reads the same as one far away."""
    return max(1e-6, _dist(points[WRIST], points[MCPS["middle"]]))


def shape_of(points) -> dict:
    """Everything a letter can be described in terms of, from one frame of landmarks.

    Distances are in palm-widths, so nothing here depends on how big the hand is or how close."""
    if not points or len(points) < 21:
        return {}
    scale = _palm(points)
    curl, out = {}, {}
    for finger in FINGERS:
        tip, pip, mcp = points[TIPS[finger]], points[PIPS[finger]], points[MCPS[finger]]
        reach = _dist(tip, points[WRIST]) / scale
        knuckle = _dist(mcp, points[WRIST]) / scale
        bend = _dist(tip, mcp) / scale
        curl[finger] = "up" if reach > knuckle * 1.55 and bend > 0.95 else (
            "curled" if bend < 0.55 else "half")
        out[finger] = reach

    # The hand's own axis, wrist to knuckles. Everything below is measured along it rather than
    # down the screen, so tilting your hand doesn't turn one letter into another.
    axis = ((points[MCPS["middle"]][0] - points[WRIST][0]) / scale,
            (points[MCPS["middle"]][1] - points[WRIST][1]) / scale)

    def along(point, origin=None):
        origin = origin or points[WRIST]
        return ((point[0] - origin[0]) * axis[0] + (point[1] - origin[1]) * axis[1]) / scale

    thumb_tip, thumb_mcp = points[TIPS["thumb"]], points[MCPS["thumb"]]
    across = _dist(thumb_tip, points[MCPS["pinky"]]) / scale
    away = _dist(thumb_tip, points[MCPS["index"]]) / scale
    reach = _dist(thumb_tip, points[WRIST]) / scale
    if across < 0.75:
        thumb = "across"
    elif reach > 1.25 and away > 0.7:
        thumb = "out"
    elif along(thumb_tip, thumb_mcp) > 0.25:
        thumb = "up"
    else:
        thumb = "tucked"

    # Has the thumb come up between the fingers, or is it tucked away below them? The whole of the
    # difference between E and T.
    folded = [f for f in FINGERS if curl[f] == "curled"]
    if folded:
        behind = sum(along(points[TIPS[f]]) for f in folded) / len(folded)
        thumb_place = "beyond" if along(thumb_tip) > behind + 0.12 else "behind"
    else:
        thumb_place = "beyond"

    tips = {name: points[index] for name, index in TIPS.items()}
    touching = {f"{a}-{b}": _dist(tips[a], tips[b]) / scale < 0.34
                for i, a in enumerate(TIPS) for b in list(TIPS)[i + 1:]}

    # Which finger the thumb has gone to. M, N and T are the same fist with the thumb tucked under
    # a different finger, and this is the only thing that tells them apart.
    nearest = min(FINGERS, key=lambda f: _dist(tips["thumb"], tips[f]))

    # Crossed fingers (R). Measured along the hand's own axis rather than left-versus-right, so it
    # reads the same on either hand: has the index tip gone past the middle, towards the pinky?
    axis = (points[MCPS["pinky"]][0] - points[MCPS["index"]][0],
            points[MCPS["pinky"]][1] - points[MCPS["index"]][1])
    between = (tips["index"][0] - tips["middle"][0], tips["index"][1] - tips["middle"][1])
    crossed = (axis[0] * between[0] + axis[1] * between[1]) / (scale * scale) > 0.05

    # Spread is about the fingers that are OUT: a V is wide whether or not the ring and pinky are
    # folded away, and counting the folded ones drags the average down until it isn't.
    standing = [f for f in FINGERS if curl[f] in ("up", "half")]
    pairs = [(a, b) for a, b in (("index", "middle"), ("middle", "ring"), ("ring", "pinky"))
             if a in standing and b in standing]
    if pairs:
        spread = sum(_dist(tips[a], tips[b]) for a, b in pairs) / (len(pairs) * scale)
    else:
        spread = 0.0

    middle_mcp, wrist = points[MCPS["middle"]], points[WRIST]
    dx, dy = middle_mcp[0] - wrist[0], middle_mcp[1] - wrist[1]
    if abs(dy) > abs(dx):
        point = "up" if dy < 0 else "down"
    else:
        point = "side"

    return {"fingers": curl, "thumb": thumb, "touching": touching, "nearest": nearest,
            "crossed": crossed, "spread": "wide" if spread > 0.55 else "together", "point": point,
            "thumb_place": thumb_place, "reach": out}


def _satisfied(shape: dict, kind: str, want) -> bool:
    if kind in FINGERS:
        return shape["fingers"].get(kind) == want
    if kind == "thumb":
        return shape["thumb"] == want
    if kind == "spread":
        return shape["spread"] == want
    if kind == "point":
        return shape["point"] == want
    if kind == "touching":
        return all(shape["touching"].get(pair, False) for pair in want)
    if kind == "apart":
        return all(not shape["touching"].get(pair, False) for pair in want)
    if kind == "nearest":
        return shape["nearest"] == want
    if kind == "crossed":
        return shape["crossed"] is bool(want)
    if kind == "thumb_place":
        return shape["thumb_place"] == want
    return False


def _hands(points) -> list:
    """Accept one hand's landmarks or a list of hands, and give back a list either way."""
    if not points:
        return []
    if isinstance(points[0], dict):
        return [h.get("points") for h in points if h.get("points")]
    if isinstance(points[0], (list, tuple)) and points[0] and isinstance(points[0][0], (list, tuple)):
        return list(points)
    return [points]


def pair_shape(hands) -> dict:
    """Both hands at once, for the alphabets that need both.

    ASL spells with one hand; BSL and ISL spell with two, and in BSL the whole of a vowel is which
    finger of the flat hand the other index is touching. So a two-handed shape is each hand's own
    shape, plus the thing that only exists between them: where they are touching.

    The ACTIVE hand is the one doing the pointing - the one whose index is extended. Which hand that
    is depends on whether you are left or right handed, so it is worked out rather than assumed.
    """
    both = _hands(hands)
    if len(both) < 2:
        return {}
    shapes = [shape_of(h) for h in both]
    if not all(shapes):
        return {}
    # The pointing hand is the one showing the FEWEST fingers. "Whichever hand has its index out"
    # is not enough: the flat hand of a BSL vowel has all four out, index included, so that test
    # picks whichever happened to be seen first - and the letter comes out wrong for half of you.
    out = [sum(1 for f in FINGERS if shape["fingers"][f] == "up") for shape in shapes]
    active = 0 if out[0] <= out[1] else 1
    passive = 1 - active
    tip = both[active][TIPS["index"]]
    scale = _palm(both[passive])
    reach = {name: _dist(tip, both[passive][index]) / scale for name, index in TIPS.items()}
    nearest = min(reach, key=reach.get)
    return {"a": shapes[active], "b": shapes[passive],
            "contact": nearest if reach[nearest] < 0.55 else "",
            "gap": round(min(reach.values()), 2)}


class Alphabet:
    """One manual alphabet, as written down in a file."""

    def __init__(self, data: dict):
        self.name = str(data.get("name") or "unnamed")
        self.language = str(data.get("language") or "")
        self.hands = int(data.get("hands") or 1)
        self.note = str(data.get("note") or "")
        self.letters = dict(data.get("letters") or {})

    @classmethod
    def load(cls, name: str, where: Path | None = None) -> "Alphabet":
        folder = where or HERE
        return cls(json.loads((folder / f"{name}.json").read_text(encoding="utf-8")))

    @classmethod
    def available(cls, where: Path | None = None) -> list[str]:
        folder = where or HERE
        try:
            return sorted(p.stem for p in folder.glob("*.json"))
        except OSError:
            return []

    def read(self, shape: dict) -> tuple[str, float]:
        """The best letter for this hand shape, and how much of its description was met."""
        if not shape:
            return "", 0.0
        if self.hands >= 2:
            return self._read_pair(shape)
        best, score, evidence = "", 0.0, 0
        for letter, described in self.letters.items():
            wants = {k: v for k, v in described.items() if k != "motion"}
            if not wants:
                continue
            met = sum(1 for kind, want in wants.items() if _satisfied(shape, kind, want))
            ratio = met / len(wants)
            # A tie goes to the letter that was described in more detail and still matched all of
            # it: S says eight things about a fist and N says five, so a hand that satisfies both
            # is far more likely to be the S.
            if (ratio, met) > (score, evidence):
                best, score, evidence = letter, ratio, met
        return best, score

    def _read_pair(self, shape: dict) -> tuple[str, float]:
        """Two-handed letters: conditions on 'a' (the spelling hand), 'b' (the flat one), and
        'contact' - which finger of b the a-hand's index has landed on."""
        best, score, evidence = "", 0.0, 0
        for letter, described in self.letters.items():
            wants = {k: v for k, v in described.items() if k != "motion"}
            if not wants:
                continue
            met = 0
            for kind, want in wants.items():
                if kind == "contact":
                    met += int(shape.get("contact") == want)
                elif kind.startswith(("a.", "b.")):
                    side, _, feature = kind.partition(".")
                    met += int(_satisfied(shape.get(side) or {}, feature, want))
            ratio = met / len(wants)
            if (ratio, met) > (score, evidence):
                best, score, evidence = letter, ratio, met
        return best, score

    def needs_motion(self, letter: str) -> str:
        return str((self.letters.get(letter) or {}).get("motion") or "")


class Trail:
    """Where a fingertip has been, lately.

    J and Z are not shapes - they are the same shape as I and D with a movement drawn in the air, so
    they cannot be read from a single frame however good it is. This keeps a second of the tip's path,
    in palm widths from the wrist, so it means the same whatever size your hand is or where you hold
    it.
    """

    WINDOW = 1.3        # seconds of path kept
    MOVED = 0.9         # palm widths travelled before it is a movement rather than a wobble
    TURN = 0.35         # how far it must go the other way to count as a change of direction

    def __init__(self):
        self.path: list[tuple[float, float, float]] = []       # (t, x, y)

    def clear(self) -> None:
        self.path = []

    def add(self, point, scale: float, now: float) -> None:
        """Where the tip is in the frame, measured in palm widths.

        In the frame, not relative to the wrist: a J is drawn by moving the whole hand, so measuring
        the tip against its own wrist subtracts exactly the movement we are looking for. The palm is
        the ruler, so the same gesture reads the same close to the camera and far from it."""
        if not point or scale <= 0:
            return
        self.path.append((now, point[0] / scale, point[1] / scale))
        self.path = [p for p in self.path if now - p[0] <= self.WINDOW]

    def _legs(self, index: int) -> list[float]:
        """The run of movement along one axis, split wherever it turns back on itself."""
        if len(self.path) < 4:
            return []
        legs, run, last = [], 0.0, None
        for before, after in zip(self.path, self.path[1:]):
            step = after[index] - before[index]
            if last is not None and step * last < 0 and abs(run) > self.TURN:
                legs.append(run)
                run = 0.0
            run += step
            if abs(step) > 1e-4:
                last = step
        if abs(run) > self.TURN:
            legs.append(run)
        return legs

    def travelled(self) -> float:
        return sum(math.dist(a[1:], b[1:]) for a, b in zip(self.path, self.path[1:]))

    def settled(self, now: float, quiet: float = 0.28) -> bool:
        """Has the hand stopped? A letter must not be taken mid-stroke: the shape of a J is an I all
        the way through the drawing of it, so committing the moment the shape holds still gives you
        an I and throws the movement away."""
        lately = [p for p in self.path if now - p[0] <= quiet]
        if len(lately) < 2:
            return True
        return sum(math.dist(a[1:], b[1:]) for a, b in zip(lately, lately[1:])) < 0.25

    def shape(self) -> str:
        """'zigzag' for a Z, 'hook' for a J, '' for a hand that is simply being held still."""
        if self.travelled() < self.MOVED:
            return ""
        across, down = self._legs(1), self._legs(2)
        if len(across) >= 3:
            return "zigzag"                    # over, back, over: the three strokes of a Z
        if len(down) >= 1 and down[0] > self.TURN and len(across) >= 1:
            return "hook"                      # down, then away: the tail of a J
        return ""


class Speller:
    """Landmarks in, words out.

    A letter is only taken once the same shape has been held still for a moment - people pass
    through half of the alphabet on the way to the letter they meant - and the same letter twice
    running has to be let go of and made again, or "hello" would be impossible."""

    def __init__(self, alphabet: Alphabet, hold: float = HOLD, confidence: float = CONFIDENCE,
                 gap: float = GAP):
        self.alphabet = alphabet
        self.hold = hold
        self.confidence = confidence
        self.gap = gap
        self.letters: list[str] = []
        self.words: list[str] = []
        self._candidate = ""
        self._since = 0.0
        self._last_taken = ""
        self._released = True
        self._quiet_since = 0.0
        self.trail = Trail()

    def spelled(self) -> str:
        return "".join(self.letters)

    def sentence(self) -> str:
        return " ".join(self.words + ([self.spelled()] if self.letters else [])).strip()

    def clear(self) -> None:
        self.letters, self.words = [], []
        self._candidate, self._last_taken, self._released = "", "", True
        self.trail.clear()

    def moving(self, points, now: float) -> str:
        """What the hand has been drawing in the air, if anything."""
        both = _hands(points)
        if not both:
            self.trail.clear()
            return ""
        hand = both[0]
        if len(hand) < 21:
            return ""
        shape = shape_of(hand)
        # follow whichever finger is doing the drawing: the pinky for J, the index for Z
        which = "pinky" if shape and shape["fingers"]["pinky"] == "up" else "index"
        self.trail.add(hand[TIPS[which]], _palm(hand), now)
        return self.trail.shape()

    def instead(self, letter: str, shape: dict, motion: str) -> str:
        """The moving letter that shares this shape, if the hand was moving that way.

        Data rather than a special case: any alphabet can say a letter is a movement, and the letter
        it is drawn from is simply the one whose description it also matches."""
        if not motion:
            return letter
        for name, described in self.alphabet.letters.items():
            if self.alphabet.needs_motion(name) != motion:
                continue
            wants = {k: v for k, v in described.items() if k != "motion"}
            if wants and self.alphabet.read({**shape}) and all(
                    _satisfied(shape, kind, want) for kind, want in wants.items()
                    if not kind.startswith(("a.", "b.")) and kind != "contact"):
                return name
        return letter

    def look(self, points) -> dict:
        """The shape in front of the camera, read the way this alphabet spells."""
        if self.alphabet.hands >= 2:
            return pair_shape(points)
        both = _hands(points)
        return shape_of(both[0]) if both else {}

    def feed(self, points, now: float) -> dict:
        """One frame. Returns what changed: {} for nothing, else a letter, a word or a lost hand."""
        motion = self.moving(points, now)
        shape = self.look(points)
        letter, score = self.alphabet.read(shape) if shape else ("", 0.0)

        if not shape or score < self.confidence:
            if self._quiet_since == 0.0:
                self._quiet_since = now
            self._candidate = ""
            self._released = True
            if self.letters and now - self._quiet_since >= self.gap:
                word = self.spelled()
                self.letters = []
                self.words.append(word)
                return {"word": word, "sentence": self.sentence()}
            return {}

        self._quiet_since = 0.0
        if letter != self._candidate:
            self._candidate, self._since = letter, now
            return {}
        if now - self._since < self.hold:
            return {"holding": letter, "for": round(now - self._since, 2)}
        if letter == self._last_taken and not self._released:
            return {}
        if not self.trail.settled(now):
            return {"holding": letter, "for": round(now - self._since, 2), "drawing": True}
        letter = self.instead(letter, shape, motion)
        self.letters.append(letter)
        self.trail.clear()
        self._last_taken, self._released = letter, False
        self._candidate, self._since = "", now
        return {"letter": letter, "spelled": self.spelled()}
