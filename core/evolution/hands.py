"""Everything the evolution loop is allowed to do to JARVIS, in one place.

maintenance.py decides *whether*; this decides *how*. They are separate files because the deciding has
to be testable without a machine full of real skills, and because the list of things the loop can
physically do should be readable in one sitting: repair a skill, build one, retire one, put one back,
read the gaps, run the benchmark. That is all of it.

Rolling back is the one worth reading twice. A repaired skill goes back to the exact source it had
before the repair - kept at the moment probation started, not re-derived later - and a skill that was
built from nothing is removed entirely, because "the version before" was an empty space.
"""
from __future__ import annotations

import time
from pathlib import Path

from . import bench, maintenance, telemetry


class Hands(maintenance.Hands):
    def __init__(self, jarvis):
        self.jarvis = jarvis

    # ---- looking ---------------------------------------------------------------------------------

    def health(self, skill: str) -> dict:
        return telemetry.health(skill)

    def _file(self, skill: str) -> Path:
        found = self.jarvis.registry.get(skill)
        if found is not None and getattr(found, "path", None):
            return Path(found.path)
        return self.jarvis.registry.directory / f"{skill}.py"

    def source(self, skill: str) -> str:
        try:
            return self._file(skill).read_text(encoding="utf-8")
        except OSError:
            return ""

    def gaps(self) -> list[dict]:
        from .. import gaps

        try:
            asked_before = self.jarvis.memory.interactions()
        except OSError:
            return []
        return gaps.several(asked_before, limit=4,
                            handled=lambda text: bool(self.jarvis.candidates(text)))

    def lessons(self) -> list[str]:
        """What drafting keeps getting wrong - the raw material a forge rule is distilled from."""
        try:
            return list(self.jarvis.learning.recent_lessons(limit=40,
                                                            kinds=("build_failed", "skill_crashed")))
        except Exception:
            return []

    def request_for(self, subject: str) -> str:
        """The words that originally asked for this, so a rebuild starts from the request rather than
        from the name of the file that failed."""
        found = self.jarvis.registry.get(subject)
        described = getattr(found, "description", "") if found else ""
        return described or subject

    def benchmark(self) -> dict:
        return bench.run(self.jarvis.llm, self.jarvis.settings, source="drift")

    # ---- changing --------------------------------------------------------------------------------

    def repair(self, skill: str, why: str, known_cases: list) -> tuple[bool, str]:
        """Rewrite a failing skill. Everything already learned about it is handed to the forge, so a
        repair cannot quietly undo a fix made last month."""
        target = self.jarvis.registry.get(skill)
        if target is None:
            return False, f"there is no skill called '{skill}' any more"
        if getattr(target, "origin", "") != "evolved":
            return False, f"'{skill}' is built in - I don't rewrite those on my own"
        reason = why
        if known_cases:
            reason += ("\n\nIt must still handle every one of these, which earlier versions got wrong:\n"
                       + "\n".join(f"- {c.get('ask', '')}" for c in known_cases[:8]))
        outcome = self.jarvis.evolution.improve(target, reason=reason)
        if outcome.kind == "skill":
            return True, "repaired"
        return False, (outcome.detail or outcome.kind)[:200]

    def build(self, request: str) -> tuple[bool, str, str]:
        outcome = self.jarvis.evolution.handle_missing(request, build_only=True)
        if outcome.kind == "skill" and outcome.skill is not None:
            return True, outcome.skill.name, ""
        return False, "", (outcome.detail or outcome.kind)[:200]

    def retire(self, skill: str) -> bool:
        """Move a skill out of the way. Never deleted - retiring is a guess about what you stopped
        wanting, and a wrong guess has to be undoable."""
        found = self._file(skill)
        if not found.is_file():
            return False
        attic = Path(self.jarvis.registry.directory).parent / "evolution_engine" / "archive"
        try:
            attic.mkdir(parents=True, exist_ok=True)
            found.replace(attic / f"{found.stem}.retired-{time.strftime('%Y%m%d-%H%M%S')}.py")
            self.jarvis.registry.reload()
            return True
        except OSError:
            return False

    def roll_back(self, entry: dict) -> bool:
        skill = str(entry.get("skill") or "")
        previous = entry.get("previous_code") or ""
        found = self._file(skill)
        try:
            if previous:
                found.parent.mkdir(parents=True, exist_ok=True)
                found.write_text(previous, encoding="utf-8")
            else:
                found.unlink(missing_ok=True)      # it was built from nothing; nothing is where it goes
            self.jarvis.registry.reload()
            return True
        except OSError:
            return False
