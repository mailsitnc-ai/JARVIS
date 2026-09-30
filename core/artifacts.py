"""What a file has to look like to actually be the thing it is named.

JARVIS was asked for an image of a soda can. The model answered, quite correctly, "I'm sorry, but I can't
provide binary image data directly" - and JARVIS saved that sentence to the Desktop as soda.png and
reported "Wrote soda.png (1 lines)". Twice, because being told it had failed produced the same answer
again. Every layer did its job: the model refused honestly, the writer wrote what it was given, the
reply described what had happened. Nobody checked whether the artifact was the thing that had been asked
for.

That is the gap this closes. A claim has to be backed by the file. A .png that does not begin with the
eight bytes every PNG begins with is not a PNG, whatever the skill that made it says, and saying so is
cheap, certain and needs no model at all.

Two jobs:

  before writing  - the action broker refuses text into a binary format, so no skill can make a lying
                    file in the first place. That covers skills that do not exist yet, which is the only
                    kind of coverage worth having in something that writes its own.
  after running   - a reply that claims a file is checked against the file, so "saved to your Desktop"
                    is either true or is not said.

Signatures only, never a decoder. Being sure a PNG starts with a PNG header needs eight bytes and no
dependencies; deciding whether it is a *good* picture of a soda can is not this module's business.
"""
from __future__ import annotations

from pathlib import Path

# The first bytes of the real thing. (offset, bytes) - offset is almost always 0.
SIGNATURES: dict[str, list[tuple[int, bytes]]] = {
    ".png": [(0, b"\x89PNG\r\n\x1a\n")],
    ".jpg": [(0, b"\xff\xd8\xff")],
    ".jpeg": [(0, b"\xff\xd8\xff")],
    ".gif": [(0, b"GIF87a"), (0, b"GIF89a")],
    ".bmp": [(0, b"BM")],
    ".ico": [(0, b"\x00\x00\x01\x00")],
    ".webp": [(0, b"RIFF"), (8, b"WEBP")],
    ".tif": [(0, b"II*\x00"), (0, b"MM\x00*")],
    ".tiff": [(0, b"II*\x00"), (0, b"MM\x00*")],
    ".pdf": [(0, b"%PDF-")],
    ".zip": [(0, b"PK\x03\x04")],
    ".docx": [(0, b"PK\x03\x04")],
    ".xlsx": [(0, b"PK\x03\x04")],
    ".pptx": [(0, b"PK\x03\x04")],
    ".mp3": [(0, b"ID3"), (0, b"\xff\xfb"), (0, b"\xff\xf3"), (0, b"\xff\xf2")],
    ".wav": [(0, b"RIFF"), (8, b"WAVE")],
    ".flac": [(0, b"fLaC")],
    ".ogg": [(0, b"OggS")],
    ".mp4": [(4, b"ftyp")],
    ".mov": [(4, b"ftyp")],
    ".m4a": [(4, b"ftyp")],
    ".gz": [(0, b"\x1f\x8b")],
    ".sqlite": [(0, b"SQLite format 3\x00")],
    ".ttf": [(0, b"\x00\x01\x00\x00")],
    ".woff2": [(0, b"wOF2")],
}

# Formats that are pictures but are written as text - so "an image" does not always mean bytes.
TEXT_IMAGES = {".svg": (b"<svg", b"<?xml"), ".eps": (b"%!PS",)}

# What a human would call these, when explaining what went wrong.
CALLED = {".png": "PNG image", ".jpg": "JPEG image", ".jpeg": "JPEG image", ".gif": "GIF image",
          ".bmp": "bitmap image", ".webp": "WebP image", ".ico": "icon", ".pdf": "PDF document",
          ".zip": "zip archive", ".docx": "Word document", ".xlsx": "Excel workbook",
          ".pptx": "PowerPoint deck", ".mp3": "MP3 audio", ".wav": "WAV audio", ".mp4": "MP4 video",
          ".mov": "QuickTime video", ".svg": "SVG image"}


def suffix_of(path) -> str:
    return Path(str(path)).suffix.lower()


def name_for(suffix: str) -> str:
    return CALLED.get(suffix.lower(), suffix.lstrip(".").upper() + " file")


def is_binary_format(suffix: str) -> bool:
    return suffix.lower() in SIGNATURES


def is_checkable(suffix: str) -> bool:
    """Do we know what this kind of file must start with? Everything else is left alone."""
    key = suffix.lower()
    return key in SIGNATURES or key in TEXT_IMAGES


def looks_right(data: bytes, suffix: str) -> bool:
    key = suffix.lower()
    if key in TEXT_IMAGES:
        start = bytes(data)[:400].lstrip()
        return any(start.startswith(mark) for mark in TEXT_IMAGES[key])
    marks = SIGNATURES.get(key)
    if not marks:
        return True                     # nothing known about it: not ours to judge
    raw = bytes(data)
    return all(raw[at:at + len(mark)] == mark for at, mark in marks)


def why_wrong(data: bytes, path) -> str:
    """Why this content is not the file it is about to be called, or "" when it is fine.

    Written for two readers: the user, who needs to know the thing they asked for was not made, and the
    model drafting the next attempt, which needs to know what to do instead.
    """
    suffix = suffix_of(path)
    if not is_checkable(suffix):
        return ""
    if not data:
        return f"{Path(str(path)).name} would be empty, so it is not a {name_for(suffix)}."
    if looks_right(data, suffix):
        return ""
    kind = name_for(suffix)
    looks_like_prose = _is_text(data)
    detail = (f" It is ordinary text ({_peek(data)}), which no {kind} begins with."
              if looks_like_prose else "")
    return (f"That content is not a {kind}, so writing it as {Path(str(path)).name} would make a file "
            f"nothing can open.{detail} A {kind} has to be produced by something that makes one - for a "
            f"picture, draw it with Pillow and save with img.save(path); never write a description, an "
            f"apology or a script into the file itself.")


def _is_text(data: bytes) -> bool:
    try:
        bytes(data)[:400].decode("utf-8")
        return True
    except UnicodeDecodeError:
        return False


def _peek(data: bytes, width: int = 60) -> str:
    try:
        text = bytes(data)[:width].decode("utf-8", "replace").strip()
    except Exception:
        return "unreadable"
    return repr(" ".join(text.split())[:width])


def check_file(path) -> str:
    """The same question, asked of a file already on disk. "" when there is nothing wrong with it."""
    target = Path(str(path)).expanduser()
    suffix = suffix_of(target)
    if not is_checkable(suffix):
        return ""
    try:
        if not target.is_file():
            return f"{target.name} isn't there."
        head = target.read_bytes()[:512]
    except OSError as exc:
        return f"{target.name} couldn't be read ({exc})."
    if not head:
        return f"{target.name} is empty, so it won't open."
    if looks_right(head, suffix):
        return ""
    return (f"{target.name} isn't a {name_for(suffix)} - it starts with {_peek(head)}, so nothing will "
            f"open it.")


# ---- is it a picture of the right thing? -------------------------------------------------------

PICTURES = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".svg"}

_SUBJECT_STOP = frozenset(
    "a an the of my me you your and or to in on at for with please jarvis generate create make draw "
    "produce render image picture photo save saved saving it them file files desktop documents folder "
    "downloads as into onto about some new nice good".split())


def subject_of(request: str) -> list[str]:
    """The words that say what the picture is meant to be of - "soda", "can" from "an image of a soda can"."""
    import re

    after = re.split(r"\b(?:of|showing|depicting|with)\b", str(request or ""), maxsplit=1)
    words = re.findall(r"[a-z]{3,}", (after[-1] if len(after) > 1 else str(request or "")).lower())
    return [w for w in dict.fromkeys(words) if w not in _SUBJECT_STOP][:4]


def wrong_subject(path, request: str, describe=None) -> str:
    """Look at the picture and say whether it is of the thing that was asked for. "" if it is, or if
    there is no way to tell.

    This is the check the type check cannot make. `generated.png` was a real PNG, 800x600, that opened
    perfectly - and what it contained was the sentence "of a soda can and save it to my desktop" in
    black text on white. Structurally beyond reproach, and not a picture of a soda can.

    JARVIS already has an eye (core/vision.py). Using it on its own output is the only way it can tell
    the difference, and it is the difference between a check and a formality. Silent whenever there is
    no vision model, no subject to look for, or any doubt: a false accusation here would send a working
    skill back to be rebuilt.
    """
    if suffix_of(path) not in PICTURES:
        return ""
    wanted = subject_of(request)
    if not wanted:
        return ""
    if describe is None:
        try:
            from .vision import describe_image as describe
        except Exception:
            return ""
    seen = describe(str(path), "In under 20 words: what object or scene is in this image? "
                               "If it is only text, say: TEXT ONLY, and quote it.")
    if not seen or seen.startswith("("):
        return ""                       # no model, or it could not be read: say nothing rather than guess
    low = str(seen).lower()
    # Asked first, because a description of a caption QUOTES the caption - so the subject words are all
    # present in a picture that contains none of the subject. "soda" and "can" both appear in
    # 'TEXT ONLY: "of a soda can and save it to my desktop"', and the word match waves it through.
    if "text only" in low:
        return (f"the file is a valid image, but it contains only text - {str(seen).strip()[:100]}. "
                f"Writing the words is not drawing {' '.join(wanted)}; draw the subject with shapes.")
    if any(word in low for word in wanted):
        return ""
    return (f"the file is a valid image, but it is not a picture of {' '.join(wanted)} - it shows "
            f"{str(seen).strip()[:120]}.")
