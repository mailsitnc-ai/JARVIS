"""A small patch of disk of its own for each skill, so a skill can remember something.

Every skill JARVIS has ever built starts from nothing each time it runs. That caps what evolution can
produce at one-shot answers: a skill can convert a temperature or fetch a price, but it cannot keep a
tally, a habit streak, a reading list, or the last thing it saw - anything whose value is that it
accumulates. "Build me something that tracks X" was unbuildable, and the forge had no way to say so.

So each skill gets one JSON file, named after it, and `context["store"]`:

    store.get("streak", 0)              read, with a default
    store.set("streak", 4)              write one key
    store.update(streak=4, last="mon")  several at once
    store.all()                         the whole dict
    store.clear()                       start again

Kept deliberately dull. One flat dict per skill, JSON only, written whole or not at all, and capped - a
skill in a loop can append to its own file as enthusiastically as it likes without filling the disk. No
sharing: a skill cannot read another's file, because the name it is given is its own.

Dependency-free on purpose (it imports nothing from JARVIS), so the sandbox harness can load it by path
the way it already loads the contract and the action broker, and hand a candidate skill a throwaway store
in a temp directory. A skill that keeps a tally is therefore verified keeping one, and nothing it writes
during verification survives.

Ada-SI does this with custom_tools/skill_data/<name>.json for its interactive skills; here every skill
gets one, because a headless skill has just as much reason to count something.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

CAP = 256 * 1024        # per skill: a store bigger than this is a runaway, not a memory
_NAME = re.compile(r"[a-z0-9_]{1,60}")


class StoreFull(RuntimeError):
    """The skill tried to keep more than it is allowed to."""


class Store:
    """One skill's JSON file. Give it the folder and the skill's own name."""

    def __init__(self, directory, name: str, cap: int = CAP):
        clean = str(name or "").strip().lower()
        if not _NAME.fullmatch(clean):
            raise ValueError(f"not a skill name: {name!r}")
        self.name = clean
        self.directory = Path(directory)
        self.path = self.directory / f"{clean}.json"
        self.cap = int(cap)

    # ---- reading ---------------------------------------------------------------------------------

    def all(self) -> dict:
        """Everything kept. A missing, empty or corrupt file reads as {} - a skill must never crash
        because its own notes got truncated by a power cut."""
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def get(self, key: str, default=None):
        return self.all().get(str(key), default)

    def __contains__(self, key) -> bool:
        return str(key) in self.all()

    def __len__(self) -> int:
        return len(self.all())

    # ---- writing ---------------------------------------------------------------------------------

    def write(self, data: dict) -> dict:
        """Replace the lot. Returns what was stored."""
        if not isinstance(data, dict):
            raise ValueError("a store holds a dict")
        try:
            body = json.dumps(data, ensure_ascii=False, indent=2, default=str)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"a store holds JSON: {exc}") from exc
        if len(body.encode("utf-8")) > self.cap:
            raise StoreFull(f"'{self.name}' tried to keep more than {self.cap // 1024} KB; "
                            f"keep less, or keep a summary")
        self.directory.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(body, encoding="utf-8")
        os.replace(tmp, self.path)      # whole or not at all
        return data

    def set(self, key: str, value) -> dict:
        data = self.all()
        data[str(key)] = value
        return self.write(data)

    def update(self, **fields) -> dict:
        data = self.all()
        data.update(fields)
        return self.write(data)

    def forget(self, key: str) -> bool:
        data = self.all()
        if str(key) not in data:
            return False
        del data[str(key)]
        self.write(data)
        return True

    def clear(self) -> None:
        try:
            self.path.unlink()
        except OSError:
            pass

    def __repr__(self) -> str:
        return f"<store {self.name}: {len(self)} key(s)>"


def home() -> Path:
    """Where the stores live. Only for callers inside JARVIS - the sandbox passes its own folder."""
    from .oslayer import user_data_dir

    return Path(user_data_dir()) / "skill_data"


def for_skill(name: str) -> Store:
    return Store(home(), name)


def kept() -> list[dict]:
    """Which skills have kept something, and how much - for `jarvis skills` and the panel."""
    out = []
    try:
        files = sorted(home().glob("*.json"))
    except OSError:
        return []
    for path in files:
        try:
            size = path.stat().st_size
        except OSError:
            continue
        store = Store(path.parent, path.stem)
        out.append({"skill": path.stem, "keys": len(store), "bytes": size})
    return out
