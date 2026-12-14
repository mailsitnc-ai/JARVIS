"""The skill contract, dependency-free so the sandbox harness can load it by path.

A skill is a .py file in /skills that defines:

    SKILL = {
        "name": "temperature_converter",          # unique, snake_case
        "description": "One sentence.",
        "triggers": [r"\\bcelsius\\b", ...],       # case-insensitive regexes
        "version": 1,
        "origin": "builtin" | "evolved",
    }

    def run(request: str, context: dict) -> str | None

run() returns the answer as text. A built-in skill may return None to decline a request
its triggers caught by accident; JARVIS then treats the request as unhandled.
"""
from __future__ import annotations

import inspect
import re

REQUIRED_KEYS = ("name", "description", "triggers")

# Generic words that appear in countless unrelated commands. An evolved skill whose trigger is just one
# of these (e.g. r"\bsearch\b") hijacks routing - it steals "search my google docs", "delete this email"
# and so on from the real skills. Such triggers are rejected; a skill must use a specific phrase or an
# alternation instead. (Built-in skills are trusted and exempt.)
_BROAD_WORDS = {
    "search", "find", "look", "open", "launch", "start", "close", "get", "fetch", "show", "display",
    "play", "run", "execute", "make", "create", "build", "write", "generate", "delete", "remove",
    "trash", "erase", "send", "post", "share", "message", "msg", "chat", "dm", "email", "mail", "call",
    "price", "cost", "value", "worth", "buy", "sell", "folder", "directory", "file", "files", "voice",
    "speak", "say", "talk", "read", "tell", "video", "record", "photo", "picture", "image", "screenshot",
    "code", "app", "application", "web", "site", "website", "page", "note", "notes", "doc", "docs",
    "document", "download", "upload", "list", "new", "add", "time", "date", "weather", "news", "music",
    "song", "bitcoin", "crypto", "usd", "recipe", "recipes",
    # Asking-for-help words. A skill triggering on just one of these answers every brainstorm, every
    # request for advice and every cry for help with its one canned reply (this is what let hey_ideas
    # answer "ideas" of any kind with five-minute film pitches).
    "idea", "ideas", "suggest", "suggestion", "suggestions", "recommend", "recommendation",
    "recommendations", "tip", "tips", "advice", "help", "options", "plan", "topic", "topics",
}

# The same single word has many regex spellings: r"\bsearch\b", r"(?i)^\s*(?:search)\s*$" and
# r"\A(search)\Z" all match exactly "search" and all hijack routing identically. Peel the dressing off
# before judging the word, or the rejection only catches whichever spelling we happened to picture.
_INLINE_FLAGS = re.compile(r"^\(\?[aiLmsux]+\)")
_GROUP_OPEN = re.compile(r"\((?:\?[aiLmsux]*:)?")
_DRESSING = ("\\b", "\\B", "\\A", "\\Z", "\\z", "\\s*", "\\s?", "^", "$")


def _unwrap_group(core: str) -> str | None:
    """r"(?:x)", r"(x)" and r"(?i:x)" -> "x", or None when the group is not a bare-word wrapper.

    Only a group that wraps the whole trigger and holds a single branch: r"\b(?:bitcoin|btc)\b" is the
    alternation we are asking skills to use, so unwrapping it would reject the fix we recommend.
    """
    if not core.startswith("(") or not core.endswith(")"):
        return None
    depth = 0
    index = 0
    while index < len(core):
        char = core[index]
        if char == "\\":          # an escaped paren is a literal, not a group
            index += 2
            continue
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0 and index != len(core) - 1:
                return None    # the group closes early, so it wraps only part of the trigger
        elif char == "|" and depth == 1:
            return None        # a top-level alternation is already narrower than one word
        index += 1
    if depth != 0:
        return None
    opening = _GROUP_OPEN.match(core)
    return core[opening.end():-1].strip()


def _bare_word(trigger: str) -> str:
    """The plain word a trigger reduces to, or something that is not a word (r"\\bsearch\\b" -> "search")."""
    core = str(trigger).strip()
    for _ in range(8):  # wrappers nest, so peel until it stops shrinking
        before = core
        core = _INLINE_FLAGS.sub("", core).strip()
        for token in _DRESSING:
            core = core.replace(token, "")
        core = core.strip()
        unwrapped = _unwrap_group(core)
        if unwrapped is not None:
            core = unwrapped
        if core == before:
            break
    return core.lower()


def _too_broad(trigger: str) -> bool:
    """True when a trigger reduces to exactly one generic word (r"\\bsearch\\b" -> "search")."""
    core = _bare_word(trigger)
    if core in _BROAD_WORDS:
        return True
    # r"\bideas?\b" is two bare words at once: "idea" and "ideas". Either one is enough to reject it.
    if core.endswith("?") and len(core) > 2:
        return core[:-1] in _BROAD_WORDS or core[:-2] in _BROAD_WORDS
    return False


def contract_problems(module) -> list[str]:
    problems: list[str] = []
    meta = getattr(module, "SKILL", None)
    if not isinstance(meta, dict):
        return ["module must define a SKILL dict"]

    for key in REQUIRED_KEYS:
        if key not in meta:
            problems.append(f"SKILL is missing '{key}'")

    name = meta.get("name")
    if "name" in meta and (not isinstance(name, str) or not re.fullmatch(r"[a-z][a-z0-9_]{1,59}", name)):
        problems.append(f"SKILL['name'] must be a snake_case string, but it is {name!r}")

    triggers = meta.get("triggers")
    if not isinstance(triggers, (list, tuple)) or not triggers or not all(isinstance(t, str) for t in triggers):
        # Say what was actually there. "must be a non-empty list of regex strings" tells a model writing
        # a redraft nothing it did not already believe it had done.
        problems.append(f"SKILL['triggers'] must be a non-empty list of regex strings, "
                        f"but it is {triggers!r}")
    else:
        evolved = str(meta.get("origin", "")).lower() == "evolved"
        for trigger in triggers:
            try:
                re.compile(trigger, re.IGNORECASE)
            except re.error as exc:
                problems.append(f"invalid trigger {trigger!r}: {exc}")
            if evolved and _too_broad(trigger):
                problems.append(f"trigger {trigger!r} is too broad - a single common word hijacks "
                                f"unrelated commands; use a specific phrase or an alternation")

    requires = meta.get("requires")
    if requires is not None and (not isinstance(requires, (list, tuple)) or not all(isinstance(r, str) for r in requires)):
        problems.append("SKILL['requires'] must be a list of pip package names")

    page = meta.get("page")
    if page is not None and (not isinstance(page, str) or not page.strip()):
        problems.append("SKILL['page'] must be a non-empty HTML string when present")

    run = getattr(module, "run", None)
    if not callable(run):
        problems.append("module must define run(request, context)")
    else:
        try:
            params = list(inspect.signature(run).parameters.values())
        except (TypeError, ValueError):
            params = None
        if params is not None:
            positional = [p for p in params if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)]
            if len(positional) < 2 and not any(p.kind == p.VAR_POSITIONAL for p in params):
                problems.append("run must accept two arguments: (request, context)")
    return problems
