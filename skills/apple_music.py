"""Apple Music, by voice - play something, stop it, skip it, or ask what's on.

  'play some music'   'play Chicago on music'   'pause the music'
  'next track'        'what's playing'

Spotify has its own skill; this is the one that works with the library Siri plays from.
"""
import re

SKILL = {
    "name": "apple_music",
    "description": "Control Apple Music - 'play some music', 'play Chicago on music', 'pause the "
                   "music', 'next track', 'what's playing'.",
    "triggers": [
        r"\bplay\s+(?:some\s+)?music\b",
        r"\bplay\b[^.]{0,40}\b(?:on|in|with)\s+(?:apple\s+)?music\b",
        r"\b(?:pause|stop|resume|unpause)\b[^.]{0,15}\b(?:the\s+)?music\b",
        r"\b(?:next|previous|skip|last)\s+(?:track|song)\b",
        r"\bskip\s+(?:this\s+)?(?:track|song)\b",
        r"\bwhat(?:'?s| is)\s+playing\b",
    ],
    "version": 1,
    "origin": "builtin",
}

_ASKING = re.compile(r"\bwhat(?:'?s| is)\s+playing\b", re.IGNORECASE)
_STEER = (
    (re.compile(r"\b(?:pause|stop)\b", re.IGNORECASE), "pause"),
    (re.compile(r"\b(?:resume|unpause)\b", re.IGNORECASE), "play"),
    (re.compile(r"\b(?:next|skip)\b", re.IGNORECASE), "next"),
    (re.compile(r"\b(?:previous|last)\b", re.IGNORECASE), "previous"),
)


def wanted_track(request):
    """What he asked to hear - "" for 'play some music', which means anything."""
    found = re.search(r"\bplay\s+(.+?)\s+(?:on|in|with)\s+(?:apple\s+)?music\b", request, re.IGNORECASE)
    if found:
        return " ".join(found.group(1).split()).strip(" .\"'")
    return ""


def run(request, context):
    from core import apple

    actions = context.get("actions")
    if actions is None:
        return None

    if _ASKING.search(request):
        if context.get("dry_run"):
            return "Would say what Apple Music is playing."
        ok, said = apple.now_playing()
        return said

    for pattern, verb in _STEER:
        if pattern.search(request):
            return actions.music(verb)

    track = wanted_track(request)
    return actions.music("play", track)
