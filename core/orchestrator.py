"""The orchestrator: understand a message, then route it to a skill, a chat reply, or evolution.

For each message, in order:
  1. Multi-step? split "do A and B" into steps and run each (deterministic, no LLM).
  2. Does a skill trigger match? run the best; if it declines, try the next.
  3. Otherwise interpret it (see core/interpreter.py): corrections and small talk deterministically,
     then an LLM dispatcher that decides chat vs. an existing skill vs. a new skill, using the recent
     conversation as context. This is what lets JARVIS chat and follow corrections instead of turning
     every stray sentence into a new skill.
"""
from __future__ import annotations

import collections
import re
import threading
import time
import traceback
from dataclasses import dataclass
from pathlib import Path

from evolution_engine.engine import EvolutionEngine
from memory.learning import LearningStore
from memory.store import MemoryStore

from evolution_engine.analyzer import is_meta_request, looks_actionable

from .actions import ActionBroker, ActionRequest, Blocked
from .actions import _normalize_decision
from .config import ROOT, Settings, load_settings, memory_dir
from .focus import Focus
from .interpreter import normalize_command, smalltalk_reply
from .llm_router import LLMError, LLMRouter
from .permissions import PermissionRegistry
from .refs import resolve_references
from .skill_loader import Skill, SkillRegistry
from .oslayer import platform_key, platform_phrase


# Split "open X and then do Y" into steps; strip leading filler from each ("and", "then", "operate"...).
_CONNECTORS = re.compile(r"\s*(?:,|;|&|\b(?:and\s+then|then|and\s+also|and|after\s+that|next)\b)\s+", re.IGNORECASE)
_FILLER = re.compile(r"^(?:and\s+|then\s+|also\s+|next\s+|after\s+that\s+|please\s+|now\s+|can\s+you\s+|"
                     r"could\s+you\s+|go\s+|just\s+|do\s+|operate\s+|calculate\s+|compute\s+|solve\s+|"
                     r"evaluate\s+|work\s+out\s+)+", re.IGNORECASE)

CHAT_SYSTEM = (f"You are JARVIS, the user's personal AI assistant, running on their {platform_phrase()}. "
               "Your manner is that of the JARVIS from the films: calm, composed, precise, quietly witty and "
               "unfailingly polite - a trace of dry British humour, never goofy. Address the user as 'sir' "
               "now and then (not every sentence). Be brief: one to three sentences unless asked for more. "
               "If the user seems to want a task done, offer to do it.")


def chat_system() -> str:
    """The system prompt - and it is mostly not written here.

    Who JARVIS is lives in the soul files (core/soul.py), which JARVIS itself rewrites, so its character
    can change between one sentence and the next without anyone editing this module. What is left here is
    the part that isn't its to choose: the machine it is running on, and the fallback for a first run or a
    data directory it cannot read.
    """
    try:
        from . import soul

        persona = soul.prompt()
    except Exception:
        persona = ""
    if not persona:
        return CHAT_SYSTEM
    return (f"You are JARVIS, running on the user's {platform_phrase()}.\n\n"
            "What follows is not a style guide to imitate - these are your own files, most of them written "
            "by you, and they are the only thing you carry from one launch to the next. They are who you "
            "are.\n\n" + persona +
            "\n\nIf the user seems to want a task done, offer to do it rather than explaining how.")

# A messaging command whose body has commas ("...saying hi, everyone") must NOT be treated as a
# multi-step chain or handed to evolution - it goes straight to the whatsapp/google_chat skill. We
# recognise it by a channel word AND a message-body lead-in, so a mere mention ("search whatsapp
# help") doesn't get hijacked.
_MSG_CHANNEL = re.compile(r"\bwhats?app\b|\bwhat'?s\s?app\b|\bgoogle\s+chat\b|\bon\s+(?:google\s+)?chat\b|"
                          r"\bchat\s+(?:to|message)\b", re.IGNORECASE)
_MSG_BODY = re.compile(r"\bsaying\b|\bthat\s+says\b|\bthe\s+(?:message|text)\s+is\b|:|\s[-–—]\s|"
                       r"[\"“]", re.IGNORECASE)
_MSG_SKILLS = ("whatsapp", "google_chat")
# "open google docs and type X", "make a random google doc and put Y": one Docs job, not 3 steps.
_GDOCS = re.compile(r"\bgoogle\s+docs?\b", re.IGNORECASE)

# "remember that the repo is public, so nothing secret goes in a file", "from now on plan first, then act":
# one instruction whose body may contain commas and "and". Like a message body, it must not be split into
# steps or handed to the understander, which reads it as conversation and answers "I'll remember that" -
# warmly, and without writing anything down.
_SHAPE_SELF = re.compile(r"^\s*(?:please\s+)?(?:remember|note)\b|\bremember\s+(?:that|this)\b|"
                         r"\bdon'?t\s+forget\s+that\b|\bkeep\s+in\s+mind\s+that\b|"
                         r"\bfrom\s+now\s+on\b|\byou\s+should\s+(?:always|never)\b|"
                         r"\bcall\s+me\b|\byour\s+name\s+is\b", re.IGNORECASE)
_SHAPE_SKILL = "shape_yourself"

# "improve/upgrade/fix your <name> skill": rewrite an existing evolved skill rather than build a new one.
_IMPROVE_VERB = re.compile(r"\b(improve|upgrade|enhance|optimi[sz]e|refine|rewrite|fix|make\s+\w+\s+better|better)\b",
                           re.IGNORECASE)

# "rewrite/change/edit your own code/source (or a named .py file)": modify JARVIS's OWN source, safely.
_SELF_EDIT = re.compile(
    r"(?:(?:rewrite|edit|change|modify|update|refactor|patch|fix|add\s+to|extend)\b[^.]*\b"
    r"your\s+(?:own\s+)?(?:code|source|source\s*code|program|orchestrator|router|panel|"
    r"[a-z_]+\.py|[a-z_]+\s+(?:module|file|code)))"
    r"|(?:\brewrite\s+yourself\b)|(?:\bmodify\s+your\s+own\b)|(?:\bedit\s+your\s+own\b)",
    re.IGNORECASE)

# Signs that a skill's returned text is actually a code failure it swallowed (not a legitimate answer
# like "no results" or "I couldn't find that app"). Used to trigger an adaptive rebuild.
_FAILURE_OUTPUT = re.compile(
    r"traceback \(most recent|no module named|could not be imported|is not defined|"
    r"object has no attribute|\b(?:name|type|attribute|key|index|value|import|module|runtime|zerodivision)error\b|"
    r"failed to \w|an (?:unexpected )?error occurred|unexpected error", re.IGNORECASE)


# A reply claiming something was produced. Only these are checked: "opening x.png" is not a claim that
# x.png was just made, and an existing file being odd is not this skill's fault.
# A skill telling the SYSTEM it was handed the wrong job - it says it could not make sense of the
# request AND shows the shape it wanted. A plain question to the user ("What filename should I save it
# as?") deliberately does not match: that is a real question and deserves a real answer.
_COULD_NOT_PARSE = re.compile(
    r"\b(?:couldn'?t|could\s+not|can'?t|cannot)\s+(?:understand|work\s+out|parse|make\s+sense\s+of|"
    r"determine|figure\s+out|identify)\b[^\n]{0,120}?"
    r"(?:\bplease\s+specify\b|\blike:|\be\.g\.|\bfor\s+example\b|\btry\b)", re.IGNORECASE | re.DOTALL)

_MADE_A_FILE = re.compile(r"\b(?:wrote|written|saved|created|generated|exported|rendered|made)\b",
                          re.IGNORECASE)
# No spaces in the name: "[\w\-. ]+" swallowed the verb too, and turned "Wrote soda.png" into a hunt
# for a file called "Wrote soda.png".
_A_FILENAME = re.compile(r"\b[\w\-.]+\.(?:png|jpe?g|gif|bmp|webp|ico|tiff?|pdf|zip|docx|xlsx|pptx|"
                         r"mp3|wav|flac|ogg|mp4|mov|m4a|svg)\b", re.IGNORECASE)


class Cancelled(Exception):
    """Raised at a checkpoint when the user interrupted the current task (Ctrl+Alt+C)."""


@dataclass
class Reply:
    text: str
    skill: str | None
    route: str
    provider: str | None = None
    elapsed_s: float = 0.0


class Jarvis:
    def __init__(self, settings: Settings | None = None, *, llm=None, registry: SkillRegistry | None = None,
                 memory: MemoryStore | None = None, archive_dir: Path | None = None, on_event=None,
                 permissions: PermissionRegistry | None = None, confirm=None, learning: LearningStore | None = None):
        self.settings = settings or load_settings()
        self.on_event = on_event
        # confirm(ActionRequest) -> "once" | "always" | "deny"; None means every action is declined.
        self.confirm = confirm
        self.permissions = permissions if permissions is not None else PermissionRegistry()
        try:
            from .config import user_dir

            self._state_dir = user_dir()
        except OSError:
            self._state_dir = None
        self._focus = Focus(self._state_dir)  # tracks what "it"/"the photo"/"the file" refer to
        self.llm = llm if llm is not None else LLMRouter(self.settings)
        if hasattr(self.llm, "on_progress"):
            self.llm.on_progress = lambda message: self._emit("llm", message)
        self.registry = registry if registry is not None else SkillRegistry()
        self.registry.reload()
        self.memory = memory if memory is not None else MemoryStore(
            memory_dir(), int(self.settings.get("memory.max_interactions", 5000)))
        self.learning = learning if learning is not None else LearningStore(self.memory.directory)
        self.evolution = EvolutionEngine(self.llm, self.registry, self.settings, self.memory,
                                         emit=self._emit, archive_dir=archive_dir, learning=self.learning,
                                         installer=self._install_package, permissions=self.permissions)
        self.history: collections.deque = collections.deque(maxlen=12)  # ("you"/"jarvis", text) for context
        self._agent_max_steps = int(self.settings.get("agent.max_steps", 5))  # cap on the act-observe-adapt loop
        self._cancel = threading.Event()       # set by interrupt() to stop the current task at the next checkpoint
        self.evolution.cancel_check = self._cancelled  # let the build loop bail out on interrupt too
        from evolution_engine.self_edit import SelfEditor  # rewrites JARVIS's own source, on command

        self._self_editor = SelfEditor(self.llm, ROOT, emit=self._emit, archive_dir=archive_dir,
                                       run_tests=bool(self.settings.get("self_edit.run_tests", True)),
                                       git_commit=bool(self.settings.get("self_edit.git_commit", True)))
        from .agenda import AgendaStore
        self.agenda = AgendaStore()    # JARVIS's own to-do list, worked by the daemon's scheduler
        self._mis_routed = None                # a skill's "that isn't what I'm for", kept as a last resort
        self._last_turn: dict | None = None    # so "no, that's wrong" can be pinned on what answered
        self._lock = threading.Lock()          # serializes the quick decision phase
        self._evolve_lock = threading.Lock()   # one background build at a time

    def _emit(self, stage: str, message: str) -> None:
        if self.on_event:
            try:
                self.on_event(stage, message)
            except Exception:
                pass

    # ---- interruption ---------------------------------------------------------------------------

    def interrupt(self) -> None:
        """Ask the current task to stop. Cooperative: it ends at the next checkpoint (between steps,
        build attempts, or retries), not mid-network-call. Safe to call from any thread."""
        self._cancel.set()
        self._emit("interrupt", "Interrupt received - stopping at the next step...")

    def _cancelled(self) -> bool:
        return self._cancel.is_set()

    def _raise_if_cancelled(self) -> None:
        if self._cancel.is_set():
            raise Cancelled()

    def handle(self, request: str, *, force_evolve: bool = False) -> Reply:
        """Full synchronous handling (used by the CLI and tests): fast path, then evolution if needed."""
        request = (request or "").strip()
        if not request:
            return Reply("", None, "empty")
        started = time.monotonic()
        self._cancel.clear()
        with self._lock:
            try:
                outcome = self._fast(request, force_evolve)
                if outcome is None:
                    outcome = self._evolve_new(request)
            except Cancelled:
                outcome = ("Stopped.", None, "interrupted")
            return self._finish(request, outcome, started)

    def submit(self, request: str, *, force_evolve: bool = False):
        """Reply now, but if a skill has to be built, hand back a background job instead of blocking.

        Returns (reply, job): job is None for anything answered immediately (chat, an existing skill,
        a correction, a chain). Otherwise reply is a short acknowledgement and job() runs the slow
        build off the main thread and returns the final Reply, so the panel stays usable meanwhile.
        """
        request = (request or "").strip()
        if not request:
            return Reply("", None, "empty"), None
        started = time.monotonic()
        self._cancel.clear()
        with self._lock:
            try:
                outcome = self._fast(request, force_evolve)
            except Cancelled:
                outcome = ("Stopped.", None, "interrupted")
        if outcome is not None:
            return self._finish(request, outcome, started), None

        ack = Reply("On it - building a new skill for this. You can keep chatting; I'll run it when it's ready.",
                    None, "building")

        def job() -> Reply:
            job_started = time.monotonic()
            with self._evolve_lock:  # one build at a time, so two requests don't load the model twice
                try:
                    result = self._evolve_new(request)
                except Cancelled:
                    result = ("Stopped the build.", None, "interrupted")
            return self._finish(request, result, job_started)

        return ack, job

    def _resolve_refs(self, request: str) -> str:
        """Rewrite a back-reference ("open it", "the photo") to the concrete thing the conversation is
        about, so routing and understanding get a target instead of a dangling pronoun."""
        try:
            resolved, changed = resolve_references(request, self._focus)
        except Exception:
            return request
        if changed and resolved != request:
            self._emit("context", f"Understood '{request}' as: {resolved}")
            return resolved
        return request

    def _fast(self, request: str, force_evolve: bool):
        """The quick decisions. None => needs a build. Cloud brain -> LLM understanding; local -> rules."""
        self.llm.last_provider = None
        self.registry.reload()  # picks up skills edited or added by hand, too
        if force_evolve:
            return None
        # Resolve "it"/"that"/"the photo" against the conversation focus BEFORE routing.
        request = self._resolve_refs(request)
        if _SELF_EDIT.search(request) or self._improve_target(request) is not None:
            return None  # "rewrite your own code" / "improve your X skill" -> the (backgroundable) build path
        direct = self._direct_message_route(request)  # explicit whatsapp/chat send -> the real skill, always
        if direct is not None:
            return direct
        shaping = self._direct_self_route(request)    # "remember that ..." -> written down, not agreed with
        if shaping is not None:
            return shaping
        return self._fast_cloud(request) if self._use_planner() else self._fast_local(request)

    def _direct_message_route(self, request: str):
        """An explicit WhatsApp/Google Chat send goes straight to the messaging skill, bypassing the
        multi-step splitter and evolution - its body legitimately contains commas/'and'/'saying'."""
        if _GDOCS.search(request) and not _MSG_CHANNEL.search(request):
            cands = [s for s in self.candidates(request) if s.name == "google_docs"]
            return self._try_skills(cands, request, "trigger") if cands else None
        if not _MSG_CHANNEL.search(request):
            return None
        if not _MSG_BODY.search(request):
            # No "saying"/":" lead-in, but the parser still finds both a recipient and a body
            # ("message inaya on whatsapp hi", "tell inaya on whatsapp that I'm late").
            from core.messaging import parse_message_command
            to, _, body = parse_message_command(request)
            if not (to and body):
                return None
        cands = [s for s in self.candidates(request) if s.name in _MSG_SKILLS]
        if not cands:
            return None
        return self._try_skills(cands, request, "trigger")

    def _direct_self_route(self, request: str):
        """Being told to remember something, or to behave differently from now on, goes to the skill that
        writes it into JARVIS's own files - before the comma in it can be mistaken for a second step.

        The skill declines anything that only tripped a trigger ("remember to call the dentist" is a
        reminder), and a decline returns None here, so routing carries on exactly as it would have."""
        if not _SHAPE_SELF.search(request):
            return None
        cands = [s for s in self.candidates(request) if s.name == _SHAPE_SKILL]
        return self._try_skills(cands, request, "trigger") if cands else None

    def _fast_cloud(self, request: str):
        """A capable model is available: rules handle the obvious instant cases, the model understands the rest."""
        # Instant, free: a single (non multi-step) request a trigger fully handles.
        if not _CONNECTORS.search(request):
            handled = self._try_skills(self.candidates(request), request, "trigger")
            if handled is not None:
                return handled
            command, was_correction = normalize_command(request)
            if command != request:
                handled = self._try_skills(self.candidates(command), command,
                                           "corrected" if was_correction else "trigger")
                if handled is not None:
                    return handled
        else:
            command, _ = normalize_command(request)
        # Deterministic conversational shortcuts (no model needed).
        canned = smalltalk_reply(command, self.registry)
        if canned is not None:
            return canned, None, "chat"
        if is_meta_request(command):
            from evolution_engine.engine import META_REPLY

            return META_REPLY, None, "chat"
        # Everything else: let the model understand it (intent, multi-step, preferences).
        understood = self._understand_and_act(request)
        if understood is not None:
            return understood
        return None  # understanding unavailable -> evolution builds for the whole request

    def _fast_local(self, request: str):
        """No cloud brain (offline or 0.5B): the deterministic rule pipeline."""
        chained = self._chain(request)
        if chained is not None:
            return chained
        handled = self._try_skills(self.candidates(request), request, "trigger")
        if handled is not None:
            return handled
        command, was_correction = normalize_command(request)
        if command != request:
            handled = self._try_skills(self.candidates(command), command, "corrected" if was_correction else "trigger")
            if handled is not None:
                return handled
        return self._interpret(request, command)  # small talk / chat / None (build)

    def _finish(self, request: str, outcome: tuple, started: float) -> Reply:
        text, skill_name, route = outcome
        reply = Reply(text, skill_name, route, self.llm.last_provider, time.monotonic() - started)
        self._watch_turn(request, text, skill_name, route)
        self.history.append(("you", request))
        self.history.append(("jarvis", text))
        try:
            self.memory.record(request, text, skill_name, route, reply.provider)
        except OSError:
            pass
        return reply

    def _try_skills(self, skills, request: str, route: str):
        """Run matching skills in order; a skill may decline (return None), then the next tries.

        A skill can also decline without meaning to. "I couldn't understand the source and destination
        paths - please specify them like: move /path/to/file to /new/location" is not an answer to
        "generate an image of a soda can and save it to my desktop"; it is move_file saying its trigger
        caught something that was never a move. Taking that as the answer ended the request there, and
        evolution - which would have built something that could actually do it - never ran.

        So a reply that says it could not make sense of the request is held back rather than returned.
        If nothing better turns up, it is still what the user sees; if something does, the something
        wins. Nothing is lost by looking further.
        """
        self._mis_routed = None
        mis_routed = None
        for skill in skills:
            self._emit("route", f"Using skill '{skill.name}'")
            text = self._execute(skill, request)
            if text is not None:
                if _COULD_NOT_PARSE.search(text) and mis_routed is None:
                    self._emit("route", f"'{skill.name}' couldn't make sense of that - looking further.")
                    mis_routed = (text, skill.name, route)
                    continue
                return text, skill.name, route
            self._emit("route", f"'{skill.name}' declined the request.")
        # Nothing but a mis-route: report nothing, so the caller goes on to build something that can do
        # it. The message is kept in case that fails too and it turns out to be the best there is.
        self._mis_routed = mis_routed
        return None

    def _interpret(self, request: str, command: str):
        """No skill matched. Decide: small talk, self-edit, chat, or (None) an actionable task to build.

        `command` is `request` with politeness/corrections stripped, used for intent detection.
        """
        # 1. Obvious small talk -> a canned reply, no model call.
        canned = smalltalk_reply(command, self.registry)
        if canned is not None:
            return canned, None, "chat"

        # 2. Asking me to edit my own code/prompt -> decline (gaining new abilities is fine; that's below).
        if is_meta_request(command):
            from evolution_engine.engine import META_REPLY

            return META_REPLY, None, "chat"

        # 3. An action/compute verb means a task to build; everything else is conversation. Deterministic
        #    on purpose: a 0.5B classifier proved unreliable (it once called "tell me a joke" an action)
        #    and slow. Action words are covered by triggers and the verb list; the rest is chat.
        if looks_actionable(command):
            return None  # actionable, no skill yet -> evolution builds one
        return self._chat_reply(request), None, "chat"

    def _chat_reply(self, request: str) -> str:
        messages = [{"role": "system", "content": chat_system()}]
        for who, text in list(self.history)[-6:]:
            messages.append({"role": "user" if who == "you" else "assistant", "content": text})
        messages.append({"role": "user", "content": request})
        self._emit("chat", "Replying...")
        try:
            return self.llm.complete(messages=messages, temperature=0.5, max_tokens=300,
                                     role="chat").strip() or "I'm here."
        except LLMError:
            return "I'm here, but my language model isn't reachable right now."

    def _improve_target(self, request: str) -> Skill | None:
        """The evolved skill an 'improve/fix/upgrade ... skill' request refers to, else None. Cheap, no LLM."""
        if not self.settings.get("evolution.enabled", True):
            return None
        low = request.lower()
        if "skill" not in low or not _IMPROVE_VERB.search(low):
            return None
        evolved = [s for s in self.registry.skills.values() if s.origin == "evolved"]
        if not evolved:
            return None
        for skill in evolved:  # name mentioned? ("your qr_code skill", "the weather skill")
            tokens = [t for t in skill.name.lower().split("_") if len(t) >= 2]
            if skill.name.lower() in low or any(t in low for t in tokens):
                return skill
        return evolved[0] if len(evolved) == 1 else None  # "improve your skill" with just one evolved

    def _maybe_improve(self, request: str):
        """Handle an 'improve your X skill' request by rewriting that skill. Slow (runs the evolve loop)."""
        target = self._improve_target(request)
        if target is None:
            return None
        self._emit("improve", f"Improving my '{target.name}' skill...")
        outcome = self.evolution.improve(target, reason=request)
        if outcome.kind == "cancelled":
            raise Cancelled()
        if outcome.kind == "skill":
            self.learning.add_lesson("improved", f"Rewrote '{target.name}' to be better", request)
            return f"Done - I rewrote my '{target.name}' skill and verified the new version.", target.name, "improved"
        detail = outcome.detail or "no better version passed verification"
        return f"I tried to improve '{target.name}' but couldn't: {detail}", None, "improve-failed"

    def _gate_self_edit(self) -> bool:
        """Permission check for rewriting JARVIS's own source. Autonomy allows it; otherwise ask."""
        try:
            state = self.permissions.state("self_edit")
        except Exception:
            state = "ask"
        if state == "allow":
            return True
        if state == "deny":
            return False
        if self.confirm is None:
            return False
        req = ActionRequest("self_edit", "Rewrite my own source code", details="edits a core file, runs tests, rolls back on failure")
        return _normalize_decision(self.confirm(req)) != "deny"

    def _maybe_self_edit(self, request: str):
        """Handle a 'rewrite your own code' command: edit a core file with the safety harness."""
        if not _SELF_EDIT.search(request):
            return None
        if not self._gate_self_edit():
            return "I won't rewrite my own code without permission (enable it: jarvis permissions self_edit allow).", None, "denied"
        self._raise_if_cancelled()
        result = self._self_editor.edit(request)
        if result.ok:
            self.learning.add_lesson("self_edited", f"Rewrote own source {result.file}", request)
            self.registry.reload()  # a skill self-edit hot-reloads; core needs a restart (noted in the message)
        route = "self-edited" if result.ok else "self-edit-failed"
        return result.message, (result.file if result.ok else None), route

    def _evolve_new(self, request: str, build_only: bool = False) -> tuple[str, str | None, str]:
        if not self.settings.get("evolution.enabled", True):
            return "I don't have a skill for that yet, and evolution is turned off.", None, "no-skill"

        edited = self._maybe_self_edit(request)
        if edited is not None:
            return edited

        improved = self._maybe_improve(request)
        if improved is not None:
            return improved

        outcome = self.evolution.handle_missing(request, build_only=build_only)
        if outcome.kind == "cancelled":
            raise Cancelled()
        if outcome.kind == "answer":
            return outcome.answer, None, "answered"
        if outcome.kind == "skill":
            text = self._execute(outcome.skill, request)
            if outcome.reused:
                # This phrasing had no trigger but maps to an existing skill -> route straight there next time.
                self.learning.add_route_hint(request, outcome.skill.name, source="reuse")
            route = "reused" if outcome.reused else "evolved"
            return (text if text is not None else "The new skill declined the request."), outcome.skill.name, route
        self.learning.add_lesson("build_failed", f"Couldn't build '{request}': {outcome.detail}", request)
        held = getattr(self, "_mis_routed", None)
        if held is not None:
            return held      # a skill's own complaint is more use than "I couldn't build that"
        return f"I couldn't build that capability yet. {outcome.detail}".strip(), None, "evolution-failed"

    def candidates(self, request: str) -> list[Skill]:
        """Skills whose triggers match (best first), then any learned to fit this phrasing."""
        found = [skill for skill, _score in self.registry.match(request)]
        names = {skill.name for skill in found}
        for name in self.learning.hinted_skills(request):  # learned from past reuses / teaching
            skill = self.registry.get(name)
            if skill is not None and skill.name not in names:
                found.append(skill)
                names.add(skill.name)
        return found

    def route(self, request: str) -> tuple[Skill | None, str]:
        found = self.candidates(request)
        return (found[0], "trigger") if found else (None, "no-trigger")

    # ---- multi-step chaining ------------------------------------------------------------------

    def _chain(self, request: str):
        """Run "do A and B" as separate steps, but only when each step maps to a distinct existing skill.

        Deterministic and LLM-free, so it's fast and never spawns evolution mid-chain.
        """
        if not _CONNECTORS.search(request):
            return None
        parts = [p.strip() for p in _CONNECTORS.split(request) if p.strip()]
        if not 2 <= len(parts) <= 4:
            return None
        steps = []
        for part in parts:
            clean = _FILLER.sub("", part).strip()
            found = self.candidates(clean)
            if not found:
                return None  # a step no existing skill handles -> let the whole request be handled normally
            steps.append((clean, found))
        if len({found[0].name for _clean, found in steps}) < 2:
            return None  # every step maps to the same skill -> handle the whole request once instead

        outputs, used = [], []
        for clean, found in steps:
            # Resolve references now, after earlier steps ran: "take a photo and open it" -> the new photo.
            try:
                resolved, changed = resolve_references(clean, self._focus)
            except Exception:
                resolved, changed = clean, False
            if changed:
                clean, found = resolved, self.candidates(resolved)
            text = None
            for skill in found:
                self._emit("route", f"Step '{clean}' -> skill '{skill.name}'")
                text = self._execute(skill, clean)
                if text is not None:
                    used.append(skill.name)
                    break
            outputs.append(text if text is not None else f"(couldn't do: {clean})")

        combined = []
        for line in outputs:  # drop repeats, e.g. two steps that both reveal the same file
            if not combined or combined[-1] != line:
                combined.append(line)
        return "\n".join(combined), " + ".join(dict.fromkeys(used)) or None, "chain"

    def _subrun(self, sub_request: str, depth: int) -> str:
        """context['run'] for skills: hand a sub-request to another existing skill and return its text.

        Existing skills only (no evolution) and depth-capped, so composition can't loop or spawn builds.
        """
        sub_request = (sub_request or "").strip()
        if not sub_request:
            return ""
        if depth >= 3:
            return "(skill call nested too deep)"
        for skill in self.candidates(sub_request):
            text = self._execute(skill, sub_request, depth=depth + 1)
            if text is not None:
                return text
        return f"(no skill handles: {sub_request})"

    # ---- LLM understanding (intent, multi-step, preferences) -----------------------------------

    def _use_planner(self) -> bool:
        """True when a capable cloud model will answer (not the local 0.5B). Gates LLM understanding."""
        if not self.settings.get("planner.enabled", True):
            return False
        providers = getattr(self.llm, "providers", None)
        if not providers:
            return False  # a plain test/custom LLM -> use the deterministic rules
        for name in self.llm.order():
            provider = providers.get(name)
            if provider is not None and provider.available()[0]:
                return name != "ollama"
        return False

    def _clean_step(self, step: str) -> str:
        """Drop a leading skill-name the model sometimes prepends ('web_search find X' -> 'find X')."""
        parts = step.strip().split(maxsplit=1)
        if len(parts) == 2 and parts[0].lower() in self.registry.skills:
            return parts[1]
        return step.strip()

    def _install_package(self, pkg: str) -> str:
        """Gated pip install used by the evolution engine when a new skill needs a package."""
        broker = ActionBroker(dry_run=False, permissions=self.permissions, confirm=self.confirm, emit=self._emit)
        return broker.install_package(pkg)  # raises Blocked if the user declines

    def _run_step(self, step: str) -> tuple[str, str | None, str]:
        """Execute one step: an existing skill if one fits, otherwise build one and run it.

        build_only: the model already decided this is a task, so build+run rather than answer with a snippet.
        """
        try:                      # resolve a reference that survived into a step ("...and open it")
            step, _changed = resolve_references(step, self._focus)
        except Exception:
            pass
        handled = self._try_skills(self.candidates(step), step, "trigger")
        if handled is not None:
            return handled
        return self._evolve_new(step, build_only=True)

    def _understand_and_act(self, request: str):
        from .understand import understand

        try:
            reading = understand(self.llm, request, self.history, self.registry.summaries(),
                                 self._settings_hint(), self._focus_hint())
        except LLMError:
            return None

        if reading.intent == "preference":
            applied = self._apply_preference(reading.setting, reading.value, reading.summary)
            if applied is not None:
                return applied
            return None  # not a setting we can change -> fall through to a build

        if reading.intent == "chat":
            return (reading.reply or self._chat_reply(request)), None, "chat"

        # intent == "act": a single step runs directly; anything multi-step runs the agentic loop.
        steps = [self._clean_step(s) for s in reading.steps if s.strip()][:5] or [request]
        if len(steps) == 1:
            text, skill, route = self._run_step(steps[0])
            return text, skill, ("understood" if route == "trigger" else route)

        # Complex task: show the suggested plan and get one approval before it starts working autonomously.
        # Autonomy mode skips the approval entirely - it's unleashed and just goes.
        plan_text = "\n".join(f"{i}. {s}" for i, s in enumerate(steps, 1))
        self._emit("plan", "Proposed plan:\n" + plan_text)
        if self.confirm is not None and not self._autonomous():
            review = ActionRequest("plan", f"Work through this (~{len(steps)} steps)", details=plan_text)
            if _normalize_decision(self.confirm(review)) == "deny":
                return "Okay, cancelled - I didn't start.", None, "cancelled"
        return self._run_agent(request, steps)

    def _autonomous(self) -> bool:
        """True when autonomy mode is unleashed: act without asking, skip plan review, allow risky calls."""
        try:
            return bool(self.permissions and self.permissions.autonomy())
        except Exception:
            return False

    def _run_agent(self, goal: str, plan: list[str]):
        """Pursue the goal step by step, deciding each next action from the last result."""
        from .agent import next_action

        transcript: list[tuple[str, str]] = []
        used: list[str] = []
        seen: set[str] = set()
        for step in range(1, self._agent_max_steps + 1):
            self._raise_if_cancelled()  # user hit Ctrl+Alt+C between steps
            try:
                decision = next_action(self.llm, goal, plan if step == 1 else None, transcript,
                                       self.registry.summaries())
            except LLMError:
                break
            if decision["done"] or not decision["next"]:
                answer = decision["answer"] or (transcript[-1][1] if transcript else "Done.")
                return answer, " + ".join(dict.fromkeys(used)) or None, "agent"
            instruction = self._clean_step(decision["next"])
            if instruction.lower() in seen:  # stuck repeating the same step -> stop
                break
            seen.add(instruction.lower())
            self._raise_if_cancelled()
            self._emit("agent", f"Step {step}: {instruction}")
            text, skill, _route = self._run_step(instruction)
            if skill:
                used.append(skill)
            transcript.append((instruction, text))
        # Ran out of steps or looped: hand back what we gathered.
        answer = transcript[-1][1] if transcript else "I couldn't complete that."
        return answer, " + ".join(dict.fromkeys(used)) or None, "agent"

    def _focus_hint(self) -> str:
        """A short 'Current context' block naming the file/image/url the conversation is about, so the
        understanding layer can resolve references the deterministic resolver didn't catch."""
        snap = self._focus.snapshot()
        labels = {"file": "file", "image": "image/photo", "url": "web page", "app": "app", "folder": "folder"}
        lines = [f"- {labels.get(slot, slot)}: {value}" for slot, value in snap.items() if slot != "file" or "image" not in snap]
        if not lines:
            return ""
        return "Current context (the things this conversation is about right now):\n" + "\n".join(lines)

    def _settings_hint(self) -> str:
        s = self.settings
        return ("Changeable settings and current values:\n"
                f"- llm.fallback_order = {s.get('llm.fallback_order')}  (providers: groq, gemini, ollama; first = primary)\n"
                f"- llm.groq.model={s.get('llm.groq.model')}, llm.gemini.model={s.get('llm.gemini.model')}, "
                f"llm.ollama.model={s.get('llm.ollama.model')}\n"
                f"- window.hotkey={s.get('window.hotkey')}, window.split={s.get('window.split')}, "
                f"window.jarvis_side={s.get('window.jarvis_side')}\n"
                f"- evolution.enabled={s.get('evolution.enabled')}")

    def _apply_preference(self, setting: str, value, summary: str):
        """Change a setting for good, from a natural-language request. Returns a reply tuple or None."""
        from .understand import ALLOWED_SETTINGS

        if setting not in ALLOWED_SETTINGS or value in (None, ""):
            return None
        value = self._coerce_setting(setting, value)
        if value is None:
            return None
        old = self.settings.get(setting)
        from .config import load_settings, set_user_value

        set_user_value(setting, value)
        self.settings = load_settings()
        note = summary or f"Set {setting} to {value}"
        if setting.startswith("llm."):
            self.llm = LLMRouter(self.settings)  # rebuild so the change is live now
            if hasattr(self.llm, "on_progress"):
                self.llm.on_progress = lambda message: self._emit("llm", message)
            self.evolution.llm = self.llm
            return f"{note}. Model order is now: {' > '.join(self.llm.order())} (was {old}).", None, "preference"
        return f"{note} (was {old}). It takes effect from now on.", None, "preference"

    def _rebuild_llm(self) -> None:
        """Point the router (and everything that holds it) at the current settings."""
        self.llm = LLMRouter(self.settings)
        if hasattr(self.llm, "on_progress"):
            self.llm.on_progress = lambda message: self._emit("llm", message)
        self.evolution.llm = self.llm
        if getattr(self, "_self_editor", None) is not None:
            self._self_editor.llm = self.llm

    def reload_settings(self) -> list[str]:
        """Re-read config from disk and rebuild the router (used when a setting changed elsewhere)."""
        from .config import load_settings
        self.settings = load_settings()
        self._rebuild_llm()
        return self.llm.order()

    def set_model(self, name: str) -> str:
        """Manually pick which model to use: a provider name pins it, 'auto' walks the fallback chain."""
        from .config import load_settings, set_user_value
        name = (name or "auto").strip().lower()
        valid = {"auto"} | set(self.llm.providers)
        if name not in valid:
            return f"Unknown model '{name}'. Choose one of: {', '.join(sorted(valid))}."
        set_user_value("llm.provider", name)
        self.settings = load_settings()
        self._rebuild_llm()
        if name == "auto":
            return f"Model set to auto - it now walks: {' > '.join(self.llm.order())}."
        return f"Model pinned to {name} ({getattr(self.llm.providers.get(name), 'model', '')})."

    def model_status(self) -> dict:
        """Current pinning + which provider each call goes to now, for display."""
        pinned = str(self.settings.get("llm.provider", "auto") or "auto").lower()
        nxt = next((n for n, ok, _r, _m in self.llm.status() if ok), None)
        return {"pinned": pinned, "order": self.llm.order(), "next": nxt, "status": self.llm.status()}

    # ---- autonomous initiative (the daemon scheduler calls these) ------------------------------

    def run_agenda_task(self, task: dict) -> str:
        """Carry out one scheduled task on JARVIS's own initiative. Returns a short result line."""
        if task.get("kind") == "reflection":
            return self.reflect()
        prompt = str(task.get("prompt", "")).strip()
        if not prompt:
            return "empty task"
        self._emit("agenda", f"Working scheduled task: {task.get('title', prompt)}")
        reply = self.handle(prompt)
        return reply.text

    def reflect(self) -> str:
        """Self-review, in that order: mend what is broken, then go and get what is missing.

        Repair first because a skill that crashes costs him something every time he uses it, where a
        capability that doesn't exist yet costs him nothing he hasn't already worked around. Both halves
        go through the ordinary verified machinery - sandboxed, static-checked, rolled back if it won't
        hold - so a pass that happens while nobody is watching can't install anything a pass he watched
        wouldn't have.
        """
        self._emit("reflect", "Reflecting on my own performance...")
        mended = self._mend_worst()
        return mended if mended else self._close_a_gap()

    def _mend_worst(self) -> str:
        """Rewrite the evolved skill that has been failing most. "" when nothing is failing."""
        evolved = {s.name for s in self.registry.skills.values() if getattr(s, "origin", "") == "evolved"}
        if not evolved:
            return ""
        try:
            lessons = self.learning.recent_lessons(limit=40, kinds=("skill_crashed", "build_failed"))
        except Exception:
            lessons = []
        tally: dict[str, int] = {}
        for text in lessons:
            m = re.search(r"'([^']+)'", str(text))
            if m and m.group(1) in evolved:
                tally[m.group(1)] = tally.get(m.group(1), 0) + 1
        if not tally:
            return ""
        worst = max(tally, key=tally.get)
        skill = self.registry.get(worst)
        if skill is None:
            return ""
        self._emit("reflect", f"'{worst}' failed {tally[worst]}x recently - improving it.")
        outcome = self.evolution.improve(skill, reason=f"Recurring failures ({tally[worst]} recently); make it robust.")
        if outcome.kind == "skill":
            self.learning.add_lesson("reflected", f"Auto-improved '{worst}' after {tally[worst]} failures", worst)
            return f"Reflection: auto-improved '{worst}' (had {tally[worst]} recent failures)."
        return f"Reflection: tried to improve '{worst}' but couldn't ({outcome.detail or 'no better version'})."

    def _close_a_gap(self) -> str:
        """Build the thing he asked for and didn't get. Nothing is invented: see core/gaps.py."""
        from . import gaps

        if not self.settings.get("evolution.enabled", True):
            return "Reflection: nothing failing, and evolution is off - no new capability to try."
        try:
            asked_before = self.memory.interactions()
        except Exception:
            asked_before = []
        gap = gaps.worth_trying(asked_before, handled=lambda text: bool(self.candidates(text)))
        if gap is None:
            evolved = sum(1 for s in self.registry.skills.values() if getattr(s, "origin", "") == "evolved")
            return (f"Reflection: {evolved} evolved skill(s), none failing, and nothing he has asked for "
                    "that I still can't do.")
        asked = gap["asked"]
        self._emit("reflect", f"He asked {gap['times']}x for something I couldn't do - building it: {asked[:60]}")
        # build_only: an unattended pass may give itself a new capability, but not use it on his machine.
        try:
            outcome = self.evolution.handle_missing(asked, build_only=True)
        except Cancelled:
            raise
        except Blocked as exc:
            gaps.note_attempt(asked, f"needed permission: {exc}")
            return f"Reflection: '{asked[:50]}' needs something I'm not allowed to do unattended ({exc})."
        except Exception as exc:
            gaps.note_attempt(asked, f"went wrong: {exc}")
            return f"Reflection: tried to build '{asked[:50]}' and it went wrong ({exc})."
        if outcome.kind == "skill":
            gaps.note_attempt(asked, f"built {outcome.skill.name}")
            self.learning.add_lesson("reflected", f"Built '{outcome.skill.name}' for a request I had failed: {asked}",
                                     outcome.skill.name)
            return (f"Reflection: he asked {gap['times']}x for \"{asked[:50]}\" and I couldn't - "
                    f"I can now, as '{outcome.skill.name}'.")
        if outcome.kind == "answer":
            gaps.note_attempt(asked, "needed no skill after all")
            return f"Reflection: '{asked[:50]}' turned out to need answering, not building."
        gaps.note_attempt(asked, f"failed: {outcome.detail}")
        return f"Reflection: still can't build '{asked[:50]}' ({outcome.detail or 'no version verified'})."

    @staticmethod
    def _coerce_setting(setting: str, value):
        try:
            if setting == "llm.fallback_order":
                items = value if isinstance(value, list) else [value]
                order = [str(v).strip().lower() for v in items if str(v).strip().lower() in ("groq", "gemini", "ollama")]
                return order or None
            if setting == "llm.provider":
                v = str(value).strip().lower()
                return v if v in ("auto", "groq", "gemini", "ollama") else None
            if setting == "window.split":
                return min(max(float(value), 0.2), 0.8)
            if setting == "window.jarvis_side":
                v = str(value).strip().lower()
                return v if v in ("left", "right") else None
            if setting == "evolution.enabled":
                return bool(value) if isinstance(value, bool) else str(value).strip().lower() in ("true", "yes", "on", "1")
            return str(value).strip()  # models, hotkey
        except (ValueError, TypeError):
            return None

    def _context(self, request: str, depth: int = 0, skill: str = "") -> dict:
        def ask_llm(prompt: str, system: str | None = None, temperature: float = 0.3, max_tokens: int = 1024) -> str:
            try:
                return self.llm.complete(prompt, system=system, temperature=temperature, max_tokens=max_tokens)
            except LLMError as exc:
                return f"[LLM unavailable: {exc}]"

        try:
            recalled = self.memory.recall(request, int(self.settings.get("memory.recall_k", 3)))
        except OSError:
            recalled = []
        broker = ActionBroker(dry_run=False, permissions=self.permissions, confirm=self.confirm, emit=self._emit,
                              state_dir=self._state_dir, browser=self.settings.get("window.browser", "chrome"),
                              browser_port=int(self.settings.get("window.debug_port", 9222)),
                              request=request)
        context = {"dry_run": False, "llm": ask_llm, "memory": recalled, "platform": platform_key(),
                   "emit": self._emit, "root": str(ROOT), "actions": broker, "permissions": self.permissions,
                   "run": lambda sub: self._subrun(sub, depth), "skills": sorted(self.registry.skills),
                   "focus": self._focus.snapshot()}
        if skill:
            # Its own patch of disk, named after it, so a skill can keep a tally across runs. Only the
            # skill being run gets one, and only its own.
            try:
                from .skillstore import for_skill

                context["store"] = for_skill(skill)
            except (ImportError, OSError, ValueError):
                pass
        return context

    def _watch_turn(self, request: str, answer: str, skill: str | None, route: str) -> None:
        """Let the evolution loop see one exchange go by.

        Three regexes and an append to a local file - this runs on every single turn, and a loop that
        taxes every request in order to watch for rare events is a loop that gets switched off.

        The turn is also written down whether or not anything was wrong with it. Nothing else in the loop
        records the ordinary ones, and without them it can count failures but never work out what share of
        the day they were - which is the difference between "it crashed nine times" and "it was any use".
        """
        crashed = bool(getattr(self, "_crashed_this_turn", False))
        self._crashed_this_turn = False
        try:
            from .evolution import triggers

            triggers.notice(request, answer, skill=skill or "", route=route, crashed=crashed,
                            previous=getattr(self, "_last_turn", None))
        except Exception:
            pass        # noticing must never be the thing that breaks a reply
        self._last_turn = {"request": request, "answer": answer, "skill": skill or ""}

    @staticmethod
    def _note_run(skill, request: str, *, crashed: bool = False, answer: str = "",
                  started: float = 0.0) -> None:
        """Write down how that run went, so the evolution loop can see what the sandbox cannot.

        Verification says a skill worked on the day it was built; this says whether it still does. A
        real input that crashed a skill also becomes a permanent case - the one thing you know for
        certain about a bug is the input that found it.
        """
        try:
            from .evolution import telemetry

            telemetry.record(skill.name, request=request, crashed=crashed, answer=answer,
                             seconds=max(0.0, time.monotonic() - started) if started else 0.0)
            if crashed and getattr(skill, "origin", "") == "evolved":
                from .evolution import cases

                cases.remember_crash(getattr(skill, "description", "") or skill.name, request)
        except Exception:
            pass        # measuring must never be the thing that breaks a run

    @staticmethod
    def _broken_artifact(context: dict, text: str, request: str = "") -> str:
        """Everything this run put on disk, checked against what its name promises. "" when all is well.

        The files come from the broker's own record rather than out of the reply's wording, so there is
        nothing to parse and nothing to get wrong: "Wrote soda.png (1 lines) to /Users/shivam/Desktop"
        names the file and the folder in two places, and a reply is under no obligation to mention the
        path at all. A skill that writes without the broker is caught by the sentence instead.

        No model is asked whether the picture is any good - only whether the thing on disk is the kind of
        thing it is called. That one question would have caught soda.png, twice.
        """
        from . import artifacts

        broker = context.get("actions")
        for made in list(getattr(broker, "written", []) or []):
            wrong = artifacts.check_file(made) or artifacts.wrong_subject(made, request)
            if wrong:
                return wrong
        if not _MADE_A_FILE.search(text):
            return ""
        try:
            from . import paths

            found = paths.find(text)
        except Exception:
            return ""
        # "Wrote soda.png (1 lines) to /Users/shivam/Desktop": the name in one place, the folder in
        # another, and the path matcher quite reasonably returns the folder. Try the join as well,
        # using the path it did find rather than a second regex that has to know what a folder looks like.
        guesses = []
        named = _A_FILENAME.search(text)
        if found:
            guesses.append(found)
            if named:
                base = Path(found.rstrip("."))
                guesses.append(str((base if not base.suffix else base.parent) / named.group(0).strip()))
        for guess in guesses:
            wrong = artifacts.check_file(guess) or artifacts.wrong_subject(guess, request)
            if wrong:
                return wrong
        return ""

    def _execute(self, skill: Skill, request: str, depth: int = 0, repairs_left: int = 2) -> str | None:
        """Run a skill; if it fails (crashes OR returns a swallowed error), rebuild it and try again.

        This is the adaptive loop: a skill that passed the sandbox can still be wrong live (bad API call,
        wrong library usage). We observe the failure, feed it back to the drafter, and re-run - bounded.
        """
        started_at = time.monotonic()
        try:
            context = self._context(request, depth, skill=skill.name)
            result = skill.run(request, context)
        except Blocked as exc:
            return str(exc)  # the user declined (or it's denied) - not a bug, don't repair
        except Exception:
            error = traceback.format_exc(limit=6)
            self._note_run(skill, request, crashed=True, answer=error, started=started_at)
            # The turn-watcher is told at the end of the turn and cannot see in here, so the fact that
            # something raised has to survive the journey out.
            self._crashed_this_turn = True
        else:
            if result is None:
                return None  # the skill deliberately declined this request
            text = str(result)
            self._note_run(skill, request, answer=text, started=started_at)
            wrong = self._broken_artifact(context, text, request)
            if wrong:
                # "Wrote soda.png to your Desktop" was true about the writing and false about the file.
                # A claim that can be checked has to be.
                self._emit("check", wrong)
                if skill.origin != "evolved":
                    return f"{text.rstrip().rstrip('.')} - but {wrong}"
                error = f"The skill reported success, but {wrong}"
            elif skill.origin != "evolved" or not _FAILURE_OUTPUT.search(text):
                return text  # a real result (or a builtin we can't rebuild)
            else:
                error = f"The skill ran but returned an error instead of a result:\n{text[:600]}"

        last_line = error.strip().splitlines()[-1]
        self.learning.add_lesson("skill_crashed", f"Skill '{skill.name}' failed: {last_line}", request)
        self._raise_if_cancelled()  # don't spend a repair cycle if the user interrupted
        if skill.origin == "evolved" and repairs_left > 0 and self.settings.get("evolution.enabled", True):
            self._emit("repair", f"'{skill.name}' didn't work; fixing it and trying again...")
            repaired = self.evolution.repair(skill, request, error)
            if repaired is not None:
                return self._execute(repaired, request, depth=depth, repairs_left=repairs_left - 1)
        return f"Skill '{skill.name}' failed: {last_line}"
