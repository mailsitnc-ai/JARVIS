"""Everything the evolution loop is allowed to do to JARVIS, in one place.

maintenance.py decides *whether*; this decides *how*. They are separate files because the deciding has
to be testable without a machine full of real skills, and because the list of things the loop can
physically do should be readable in one sitting: repair a skill, build one, retire one, patch its own
source, put any of it back, read the gaps, run the benchmark. That is all of it.

Rolling back is the one worth reading twice. A repaired skill goes back to the exact source it had
before the repair - kept at the moment probation started, not re-derived later - and a skill that was
built from nothing is removed entirely, because "the version before" was an empty space.

Patching is the newest and the sharpest. It goes through the same harness `jarvis edit-self` uses - one
file, parsed before it is written, the whole test suite run afterwards, rolled straight back if it fails
- and then it goes on probation like everything else. What probation judges it against is not one skill's
health, because a change to the router has no skill of its own: it is judged on how well JARVIS has
served you since, and it is not judged at all until the restart that makes the new code live. A patch
acquitted by turns the old code answered would be worse than no probation.
"""
from __future__ import annotations

import time
from pathlib import Path

from . import bench, maintenance, probation, service, telemetry


class Hands(maintenance.Hands):
    def __init__(self, jarvis):
        self.jarvis = jarvis

    # ---- looking ---------------------------------------------------------------------------------

    def health(self, subject: str) -> dict:
        """How the thing under watch has been doing. A path means the whole assistant, not a skill."""
        if _is_file(subject):
            entry = next((r for r in probation.watching() if r.get("skill") == subject), None)
            return service.health_after_patch(float((entry or {}).get("started") or 0))
        return telemetry.health(subject)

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

    def patch(self, subject: str, why: str) -> tuple[bool, str, str]:
        """Rewrite one of JARVIS's own source files. (worked, which file, what happened)

        The file is chosen and read *before* the edit, because the version being replaced is what a
        rollback needs and it only exists until the edit lands.

        The permission has to be a standing `allow`, not the ordinary ask-the-person gate. That gate opens
        a confirmation prompt, and a maintenance pass runs on a background thread at four in the morning:
        asking there either blocks the loop on a question nobody is reading or gets answered by whatever
        happens to be wired to `confirm`. A thing that rewrites JARVIS's own source should be allowed in
        advance, deliberately, or not at all.
        """
        editor = getattr(self.jarvis, "_self_editor", None)
        if editor is None:
            return False, "", "I have no self-editor to do that with"
        try:
            standing = self.jarvis.permissions.state("self_edit")
        except Exception:
            standing = "ask"
        if standing != "allow":
            return False, "", ("rewriting my own source needs standing permission, not a prompt - "
                               "jarvis permissions self_edit allow")
        instruction = f"{subject}: {why}"
        try:
            rel = editor.pick(instruction)
        except Exception as exc:
            return False, "", f"I couldn't work out which file to change: {exc}"
        if not rel:
            return False, "", "I couldn't work out which of my files that is about"
        was = self.source_file(rel)
        if not was.strip():
            # Nothing to put back if this goes wrong, so it does not go ahead. Everything else in the loop
            # is undoable and this is the one change that could make JARVIS unable to undo anything.
            return False, rel, f"I couldn't read my own {rel}, so I have nothing to roll back to"
        self._before_patch = (rel, was)
        try:
            result = editor.edit(instruction, rel=rel)
        except Exception as exc:
            return False, rel, f"{type(exc).__name__}: {exc}"
        return bool(result.ok), str(result.file or rel), str(result.message or "")[:300]

    def source_file(self, rel: str) -> str:
        """One of JARVIS's own files, by repo-relative path."""
        try:
            return (Path(self.jarvis_root()) / rel).read_text(encoding="utf-8")
        except OSError:
            return ""

    def jarvis_root(self) -> Path:
        from ..config import ROOT

        return Path(ROOT)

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
        if _is_file(skill):
            # A core file is put back, never removed: deleting core/orchestrator.py because a patch to
            # it did not help would leave nothing able to put it back.
            if not previous:
                return False
            try:
                (self.jarvis_root() / skill).write_text(previous, encoding="utf-8")
            except OSError:
                return False
            from . import ledger

            ledger.log("patch_rolled_back", file=skill)
            return True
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


def _is_file(subject: str) -> bool:
    """Is this probation entry about one of JARVIS's own source files rather than a skill?

    Skills are bare names (`water_tracker`); patches are repo-relative paths (`core/understand.py`). The
    two can never be confused because a skill name cannot contain a slash.
    """
    text = str(subject or "")
    return "/" in text and text.endswith(".py")
