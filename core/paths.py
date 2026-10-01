"""What a file path looks like, in one place, on whichever computer this is.

The skills used to each carry their own idea of a path, and every one of them was written on
Windows: `[A-Za-z]:[\\/]...` and nothing else. On a Mac that quietly matches nothing, so "fix
/Users/me/thing.py" found no file, "delete /Users/me/old.txt" deleted nothing, and "open it" after
writing to an absolute path had no idea what "it" was. The behaviour was broken, not the tests.

So: one matcher, used by all of them, that knows a path can start with a drive letter, a tilde or a
slash. The awkward part is the slash, which is also in "and/or", in "12/05/2026" and in every URL
ever written - hence two segments minimum, and never directly after a colon or another slash.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

# The three ways an absolute path begins. Lazy bodies, so `of_type` can stop at the extension.
# The lookbehind matters more than it looks: without it, the `s:` of `https://` is a drive.
_DRIVE = r"(?<![A-Za-z0-9])[A-Za-z]:[\\/][^\s\"'<>|?*\n]*"
_HOME = r"~[\\/][^\s\"'<>|?*\n]+"
# A bare slash needs two segments and no colon or slash in front of it: that rules out `https://`,
# `and/or` and `12/05/2026` without ruling out `/etc/hosts`.
_ROOTED = r"(?<![:\w/])/[^\s\"'<>|?*\n/]+(?:/[^\s\"'<>|?*\n/]*)+"

ABSOLUTE = f"(?:{_DRIVE}|{_HOME}|{_ROOTED})"
_ABSOLUTE_RE = re.compile(ABSOLUTE)

_DRIVE_LAZY = r"(?<![A-Za-z0-9])[A-Za-z]:[\\/][^\s\"'<>|?*\n]*?"
_HOME_LAZY = r"~[\\/][^\s\"'<>|?*\n]+?"
_ROOTED_LAZY = r"(?<![:\w/])/[^\s\"'<>|?*\n/]+(?:/[^\s\"'<>|?*\n/]*?)+?"


def of_type(extensions: str) -> str:
    """A pattern for an absolute path ending in one of these extensions ('py|txt|md')."""
    return (f"(?:{_DRIVE_LAZY}|{_HOME_LAZY}|{_ROOTED_LAZY})"
            rf"\.(?:{extensions})\b")


def find(text: str, extensions: str = "") -> str:
    """The first absolute path in a sentence, or ''."""
    pattern = re.compile(of_type(extensions), re.IGNORECASE) if extensions else _ABSOLUTE_RE
    found = pattern.search(str(text or ""))
    return found.group(0).rstrip(".,;:!?)") if found else ""


def is_absolute(text: str) -> bool:
    """Does this look like an absolute path in its own right (not buried in a sentence)?"""
    raw = str(text or "").strip().strip("\"'")
    return bool(re.match(rf"^(?:{_DRIVE}|~[\\/]|/[^\s/])", raw))


def expand(raw) -> Path:
    """A real Path, with ~ and $HOME resolved, whatever slashes were used to write it."""
    text = str(raw or "").strip().strip("\"'")
    return Path(os.path.expandvars(os.path.expanduser(text)))


# ---- where a file the user asked for should actually land ---------------------------------------

# The folders people name out loud, and what they are called on disk.
FOLDERS = {
    "desktop": "Desktop", "documents": "Documents", "docs": "Documents", "downloads": "Downloads",
    "pictures": "Pictures", "photos": "Pictures", "music": "Music", "movies": "Movies",
    "videos": "Movies", "home": "",
}
_NAMED = re.compile(r"\b(?:on|in|to|into|onto|at)\s+(?:my\s+|the\s+)?(" + "|".join(FOLDERS) + r")\b",
                    re.IGNORECASE)


def folder_in(request: str):
    """The folder the user named out loud, as a Path - or None if they named none."""
    found = _NAMED.search(str(request or ""))
    if not found:
        return None
    return Path.home() / FOLDERS[found.group(1).lower()]


def save_target(path, request: str = ""):
    """Where to actually write something, given what the skill asked for and what the user said.

    A bare "soda_can.png" is written relative to wherever JARVIS happens to be running, which is its own
    source folder - so a picture the user asked for on their Desktop silently appears inside the
    repository and they are told it was saved. It was. Just not anywhere they will ever look.

    An absolute path is always obeyed; the user is allowed to mean it. Otherwise the folder they named
    wins, and failing that the Desktop, because somewhere visible beats somewhere tidy.
    """
    target = Path(str(path)).expanduser()
    if target.is_absolute():
        return target
    named = folder_in(request)
    base = named if named is not None else (Path.home() / "Desktop")
    return base / target
