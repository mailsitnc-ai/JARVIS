"""Who JARVIS is, kept in files that JARVIS itself rewrites.

Until now the answer to "who are you" was a string literal in the orchestrator. That makes a program
that can grow new *hands* but never a new *self*: it could write itself a skill for anything, and still
woke up every morning with exactly the character someone else typed into line 45.

So identity moves out of the source and onto disk, as five markdown files, and JARVIS gets to write them:

    SOUL.md      manner, values, where the lines are
    IDENTITY.md  its name, what it calls him, how it sounds
    USER.md      who he is and how he likes things done
    MEMORY.md    durable facts (the heartbeat keeps this one - see core/heartbeat.py)
    HABITS.md    the operating rules; the rails, changed rarely

They are loaded into the system prompt on every turn, so a change to a file is a change to the assistant
on the very next thing it says - no restart, no redeploy.

Three things keep that from being reckless:

  * the live copies live in the user's data directory, never in the repository, because this repository
    is public and USER.md is about a person;
  * every write is recorded in changes.jsonl with the text that was there before it, so `jarvis soul
    history` shows what it has made of itself and `jarvis soul revert` undoes the last move;
  * a file is capped, and the whole persona block is capped again when it goes into the prompt, so a
    model in a loop can inflate its own soul as much as it likes without quietly eating the context.

The shape is Naz Louis's Ada-SI (github.com/nazirlouis/Ada-SI), whose Scout keeps its persona in
OpenClaw-style markdown; HABITS.md is its AGENTS.md, renamed so nothing confuses it with the root
AGENTS.md that coding agents read.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULTS_DIR = ROOT / "soul_defaults"

# Order matters: this is the order they reach the model, most defining first.
FILES = ("soul", "identity", "user", "memory", "habits")

# What each file is called on disk, and the heading it gets in the prompt.
_ON_DISK = {name: name.upper() + ".md" for name in FILES}
_HEADING = {"soul": "WHO YOU ARE", "identity": "IDENTITY", "user": "THE USER",
            "memory": "WHAT YOU KNOW ABOUT HIM", "abilities": "WHAT YOU CAN ALREADY DO",
            "aims": "WHAT YOU ARE TRYING TO BECOME", "habits": "HOW YOU WORK"}

# What reaches the model, most defining first. "abilities" is not a file - it is counted from the live
# registry each time (see abilities()), and it sits before HABITS because a JARVIS that has forgotten it
# can build things refuses work it could have done in thirty seconds, which is worse than being told the
# rails twice.
# "aims" is the charter (core/evolution/charter.py): what JARVIS has concluded it should get better at,
# from its own record of how he uses it. Generated, never stored here, for the same reason as abilities -
# a copy of a thing that changes itself goes stale and is then worse than nothing. It sits after what it
# can do and before how it works, because an aim is a thing to be rather than a rule to follow.
ORDER = ("soul", "identity", "user", "memory", "abilities", "aims", "habits")

BOOTSTRAP = "BOOTSTRAP.md"   # only present on a fresh install; the ritual deletes it when it's done

CAP = 6000          # per file: a soul that won't fit on two screens isn't a soul, it's a wiki
BUDGET = 5600       # and the whole block, in the prompt, stays under this
KEEP_CHANGES = 200  # lines of history
_MORE = "\n(...)"    # what a cropped file ends with


def workspace() -> Path:
    from .oslayer import user_data_dir

    return Path(user_data_dir()) / "soul"


def path_for(name: str) -> Path:
    return workspace() / _ON_DISK[_check(name)]


def changes_path() -> Path:
    return workspace() / "changes.jsonl"


def _check(name: str) -> str:
    key = str(name or "").strip().lower().removesuffix(".md")
    if key not in FILES:
        raise KeyError(f"no such soul file: {name!r} (have: {', '.join(FILES)})")
    return key


def default(name: str) -> str:
    try:
        return (DEFAULTS_DIR / _ON_DISK[_check(name)]).read_text(encoding="utf-8")
    except OSError:
        return ""


def ensure() -> Path:
    """Seed anything missing from the shipped defaults. Safe to call on every start."""
    home = workspace()
    try:
        home.mkdir(parents=True, exist_ok=True)
    except OSError:
        return home
    # A genuinely fresh install also gets the introduction ritual. An existing one does not: JARVIS
    # already knows who it is here, and being interrogated about it again would be a step backwards.
    if not any((home / _ON_DISK[name]).exists() for name in FILES):
        try:
            _put(home / BOOTSTRAP, (DEFAULTS_DIR / BOOTSTRAP).read_text(encoding="utf-8"))
        except OSError:
            pass
    for name in FILES:
        target = home / _ON_DISK[name]
        if target.exists():
            continue
        body = default(name)
        if not body:
            continue
        try:
            _put(target, body)
        except OSError:
            pass
    return home


def _put(target: Path, body: str) -> None:
    """Write it whole or not at all - a half-written soul is worse than yesterday's."""
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_text(body, encoding="utf-8")
    os.replace(tmp, target)


def read(name: str) -> str:
    try:
        return path_for(name).read_text(encoding="utf-8")
    except OSError:
        return default(name)


def write(name: str, body: str, why: str = "") -> dict:
    """Replace one file, keeping what it said before. Returns what happened, for JARVIS to report."""
    key = _check(name)
    fresh = str(body or "").strip()
    if not fresh:
        return {"ok": False, "file": key, "detail": "refused: that would leave the file empty"}
    trimmed = fresh[:CAP]
    was = read(key)
    if trimmed.strip() == was.strip():
        return {"ok": True, "file": key, "changed": False, "detail": "already said exactly that"}
    ensure()
    try:
        _put(path_for(key), trimmed + "\n")
    except OSError as exc:
        return {"ok": False, "file": key, "detail": f"couldn't write it: {exc}"}
    _record({"at": time.time(), "file": key, "why": str(why or "")[:300], "was": was,
             "grew": len(trimmed) - len(was)})
    return {"ok": True, "file": key, "changed": True, "cropped": len(fresh) > CAP,
            "detail": f"{_ON_DISK[key]} rewritten"}


def _record(entry: dict) -> None:
    try:
        ensure()
        with changes_path().open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        return
    _prune()


def _prune() -> None:
    try:
        lines = changes_path().read_text(encoding="utf-8").splitlines()
    except OSError:
        return
    if len(lines) <= KEEP_CHANGES:
        return
    try:
        _put(changes_path(), "\n".join(lines[-KEEP_CHANGES:]) + "\n")
    except OSError:
        pass


def history(limit: int = 20, name: str | None = None) -> list[dict]:
    """What it has made of itself lately, newest first. The `was` text is dropped - see revert for that."""
    want = _check(name) if name else None
    out = []
    try:
        lines = changes_path().read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    for line in reversed(lines):
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if not isinstance(entry, dict) or (want and entry.get("file") != want):
            continue
        out.append({"at": float(entry.get("at") or 0), "file": str(entry.get("file") or ""),
                    "why": str(entry.get("why") or ""), "grew": int(entry.get("grew") or 0)})
        if len(out) >= max(1, int(limit)):
            break
    return out


def revert(name: str) -> dict:
    """Put one file back the way it was before its last change."""
    key = _check(name)
    try:
        lines = changes_path().read_text(encoding="utf-8").splitlines()
    except OSError:
        lines = []
    for line in reversed(lines):
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict) and entry.get("file") == key:
            was = str(entry.get("was") or "")
            if not was.strip():
                return {"ok": False, "file": key, "detail": "the version before that one was empty"}
            return write(key, was, why="reverted")
    return {"ok": False, "file": key, "detail": f"{_ON_DISK[key]} has never been changed"}


def reset(name: str | None = None) -> list[str]:
    """Back to the files as shipped. `name` for one of them, None for all."""
    names = [_check(name)] if name else list(FILES)
    done = []
    for key in names:
        body = default(key)
        if body and write(key, body, why="reset to the shipped default").get("changed"):
            done.append(_ON_DISK[key])
    return done


def bootstrap_path() -> Path:
    return workspace() / BOOTSTRAP


def read_bootstrap() -> str:
    try:
        return bootstrap_path().read_text(encoding="utf-8")
    except OSError:
        return ""


def bootstrapping() -> bool:
    """True while the introduction ritual is still unfinished.

    Seeds first, so asking the question on a brand-new install gets the real answer rather than "no,
    because nothing has been written down yet".
    """
    ensure()
    return bootstrap_path().is_file()


def start_bootstrap() -> bool:
    """Put the ritual back - for a fresh start, or because he asked to do it again."""
    try:
        ensure()
        _put(bootstrap_path(), (DEFAULTS_DIR / BOOTSTRAP).read_text(encoding="utf-8"))
        return True
    except OSError:
        return False


def finish_bootstrap() -> bool:
    """Delete the ritual. JARVIS stops being introduced and starts just being itself.

    Seeds first, deliberately. Saying "done" on an install so fresh that nothing has been written yet has
    to mean "I don't want the introduction" - otherwise it reports there was none in progress, and then
    the very next thing JARVIS says begins with one.
    """
    ensure()
    try:
        bootstrap_path().unlink()
        return True
    except OSError:
        return False


def abilities(registry=None, budget: int = 520) -> str:
    """What it can actually do, counted from the live registry rather than written down anywhere.

    Ada-SI keeps a TOOLS.md for this. A file would be a copy, and a copy of a list that changes every
    time JARVIS builds itself something goes stale the first time it does - and then it is worse than
    nothing, because the model believes it. So this is generated on the way into the prompt.
    """
    try:
        if registry is None:
            from .skill_loader import SkillRegistry

            registry = SkillRegistry()
            registry.reload()
        skills = getattr(registry, "skills", {}) or {}
        names = sorted(skills)
        evolved = [n for n in names if getattr(skills[n], "origin", "") == "evolved"]
    except Exception:
        return ""
    if not names:
        return ""
    line = (f"You have {len(names)} skills right now"
            + (f", {len(evolved)} of which you built yourself" if evolved else "")
            + ". You are not limited to them: when he asks for something you have no skill for you write "
            "one, verify it in a sandbox and use it - so never say you cannot do something you could "
            "build. You can also keep notes in your own files, and rewrite your own source when asked.\n"
            "The ones you have: ")
    room = max(0, budget - len(line))
    listed = ", ".join(names)
    if len(listed) > room:
        listed = listed[:room].rsplit(",", 1)[0] + ", ..."
    return line + listed


def _aims() -> str:
    """The charter, if there is one. Never lets a missing or broken charter cost JARVIS its persona."""
    try:
        from .evolution import charter

        return charter.sentence()
    except Exception:
        return ""


def prompt(budget: int = BUDGET) -> str:
    """The persona block for the system prompt, or "" when there is nothing on disk to say.

    Everything that goes in is budgeted in one pass, in order of how much it defines JARVIS, and trimmed
    from the back: losing the tail of HABITS costs less than losing SOUL. The introduction ritual, when
    there is one, goes first and takes at most half - it is the only thing that matters on a first run,
    but it must not be able to push out the files it is there to help write.
    """
    ensure()
    pieces: list[tuple[str, str]] = []
    if bootstrapping():
        ritual = _strip_heading(read_bootstrap())
        if ritual:
            pieces.append(("YOU HAVE JUST WOKEN UP - DO THIS FIRST", ritual[:max(400, budget // 2)]))
    for name in ORDER:
        if name == "abilities":
            body = abilities()
        elif name == "aims":
            body = _aims()
        else:
            body = _strip_heading(read(name))
        if body:
            pieces.append((_HEADING[name], body))

    blocks: list[str] = []
    spent = 0
    for heading, body in pieces:
        piece = f"=== {heading} ===\n{body}"
        room = budget - spent
        if room < 200:
            break
        if len(piece) > room:
            piece = piece[:room - len(_MORE)].rstrip() + _MORE   # room means room, marker included
        blocks.append(piece)
        spent += len(piece) + 2
    return "\n\n".join(blocks)


def voice(budget: int = 900) -> str:
    """Just enough of itself to sound like itself - its identity, then as much of its soul as fits.

    The full block (`prompt()`) is for a turn that is only conversation. This one rides along with the
    understanding call, which happens on every single request, so it is kept small deliberately: the point
    is that a reply written by the classifier still comes out in JARVIS's voice rather than a stock
    assistant's, not that the classifier gets the whole character.

    Whole lines only. A voice cut off mid-sentence reads as damage, and a model shown damaged instructions
    does unpredictable things with them.
    """
    ensure()
    lines = _strip_heading(read("identity")).splitlines() + [""] + _strip_heading(read("soul")).splitlines()
    kept: list[str] = []
    spent = 0
    for line in lines:
        if spent + len(line) + 1 > budget:
            break
        kept.append(line)
        spent += len(line) + 1
    while kept and (not kept[-1].strip() or kept[-1].lstrip().startswith("#")):
        kept.pop()          # never end on a heading with nothing under it
    return "\n".join(kept).strip()


def _strip_heading(text: str) -> str:
    """Drop the file's own `# TITLE` line and any italic note under it - the prompt supplies its own."""
    lines = str(text or "").strip().splitlines()
    while lines and (not lines[0].strip() or lines[0].lstrip().startswith("# ")
                     or (lines[0].lstrip().startswith("*") and lines[0].rstrip().endswith("*"))):
        lines.pop(0)
    return "\n".join(lines).strip()


def body(name: str) -> str:
    """One file's contents without its own `# TITLE` line - what you want when quoting it back."""
    return _strip_heading(read(name))


def bare(name: str) -> bool:
    """True when a file still says only what it shipped saying - nothing has been learned into it yet."""
    return _strip_heading(read(name)) == _strip_heading(default(name))


def status() -> dict:
    home = workspace()
    files = []
    for name in FILES:
        target = home / _ON_DISK[name]
        files.append({"name": name, "file": _ON_DISK[name], "exists": target.exists(),
                      "bytes": target.stat().st_size if target.exists() else 0,
                      "untouched": bare(name)})
    return {"where": str(home), "files": files, "changes": len(history(limit=KEEP_CHANGES))}
