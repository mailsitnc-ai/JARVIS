"""Layered settings for JARVIS.

Precedence, lowest to highest:
  1. DEFAULTS below
  2. %APPDATA%\\JARVIS\\config.json      (written by `jarvis config --set key=value`)
  3. JARVIS_* environment variables; "__" separates nesting and values are parsed as JSON:
       $env:JARVIS_LLM__FALLBACK_ORDER = '["ollama","groq"]'

API keys are not settings; they live in core/keystore.py. Storing a key must never change
which provider is used: the old build pinned llm.provider on setkey, which silently
overrode the fallback order.
"""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
SKILLS_DIR = ROOT / "skills"
MEMORY_DIR = ROOT / "memory" / "data"


def memory_dir() -> Path:
    """Where the conversation history lives.

    It sits inside the repository rather than the user data directory, for the good reason that it is
    JARVIS's own working memory and moving it now would orphan everything already remembered. The
    consequence nobody noticed: JARVIS_DATA_DIR, which exists so a test run cannot touch real data,
    did not cover it. A day of test scripts wrote twelve invented requests into the real history, and
    the evolution loop - doing exactly its job - read them back and proposed building a skill for a
    request that had never been made.

    So the override applies here too. Real use is unchanged; anything with JARVIS_DATA_DIR set gets
    its own history and leaves this one alone.
    """
    override = os.environ.get("JARVIS_DATA_DIR", "").strip()
    return (Path(override) / "memory") if override else MEMORY_DIR
ARCHIVE_DIR = ROOT / "evolution_engine" / "archive"

DEFAULTS: dict[str, Any] = {
    "llm": {
        # "auto" walks fallback_order; a provider name pins every call to that provider.
        "provider": "auto",
        # Try the free cloud brains first (their limits stack), then local offline.
        # Cloud only runs once you add a key; until then it falls straight through to Ollama.
        "fallback_order": ["groq", "gemini", "ollama"],
        "timeout_s": 60,
        "max_retries": 4,
        # Different work can want a different brain: talking wants fast and personable, drafting a skill
        # wants the best coder you have. A role with an empty list falls back to llm.fallback_order
        # above. Pinning with `jarvis model <name>` overrides every role, which is what pinning is for.
        # Every role inherits fallback_order until you give it one. Shipping an invented difference here
        # was a mistake once already: putting a reasoning model first for "coder" meant its thinking ate
        # the whole token budget and every draft arrived cut off mid-string. Set these when you have a
        # model that is genuinely better at one job, not on a hunch.
        "roles": {
            "chat": [],      # conversation, understanding, the agent's next step
            "coder": [],     # drafting, repairing and self-editing code
            "memory": [],    # the half-hourly consolidation pass
            # Writes what a new skill must answer, having never seen the code. Worth pointing at a
            # DIFFERENT model from `coder` when you have one: the whole value of this call is that it was
            # not the thing being marked. Same model is still better than no second opinion.
            "checker": [],
        },
        "groq": {
            "model": "openai/gpt-oss-120b",
            "base_url": "https://api.groq.com/openai/v1",
            "extra": {"reasoning_effort": "low"},
        },
        "gemini": {
            # gemini-2.5-flash: current multimodal flash, used for vision. Verified working 2026-09-18.
            # "gemini-flash-latest" also works but its alias can 503 under load; the pinned 2.5-flash is
            # steadier. Needs a valid AI Studio key (get one at https://aistudio.google.com/apikey).
            "model": "gemini-2.5-flash",
            "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
            "extra": {},
        },
        "ollama": {
            # Full-precision 0.5B coder: half the RAM of the 1.5B. Swap in "qwen2.5-coder:1.5b" for more
            # capable skill drafts if you can close other apps while it works.
            "model": "qwen2.5-coder:0.5b-instruct-q8_0",
            "base_url": "http://127.0.0.1:11434",
            "num_ctx": 4096,
            "keep_alive": "3m",  # unload after 3 idle minutes so the RAM comes back
            "think": False,  # thinking models would spend minutes reasoning on this CPU
            "autostart": True,  # start `ollama serve` when JARVIS needs it
            "min_free_mb": 1200,  # warn when other apps leave the model less than this
            "timeout_s": 1200,
        },
    },
    "evolution": {
        "enabled": True,
        # One more go than before. An attempt is one model call; a build that fails is a capability the
        # user doesn't get, so the trade is worth it - especially now that a draft cut off mid-string
        # no longer burns one of these.
        "max_attempts": 4,
        "sandbox_timeout_s": 20,
        "sandbox_memory_mb": 256,
        # Evolved skills may not delete files, eval/exec, use ctypes or shell=True unless this is on.
        "allow_risky_calls": False,
        # A draft must also ANSWER correctly, against expectations written by a call that never sees it.
        # Costs one model call and one sandbox run per build. Off, the forge only checks that it runs.
        "check_answers": True,
    },
    "window": {
        "hotkey": "ctrl+shift+j",          # bring the interface to the front
        "interrupt_hotkey": "ctrl+shift+c",  # stop whatever JARVIS is currently doing
        "reset_hotkey": "ctrl+shift+r",      # clean slate: the screen and the short memory both
        # Which browser to open links/searches/tabs in: "chrome" reuses your Chrome window;
        # "default" uses the OS default; also "edge"/"firefox"/"brave" or a full path to the .exe.
        "browser": "chrome",
        # Chrome DevTools remote-debugging port for DOM control (read/click/type). JARVIS launches its
        # own Chrome window on this port with a dedicated profile, so it never disturbs your normal Chrome.
        "debug_port": 9222,
        "split": 0.6,  # share of the screen kept by the window you were working in
        "jarvis_side": "right",
        "ipc_port": 47821,
    },
    "remote": {
        # JARVIS on your phone: it watches ONE WhatsApp chat and does what you send it there.
        "enabled": False,
        # Which chat - your own number opens the "Message yourself" chat, which only you can post in.
        "chat": "",
        # Only messages that start with "jarvis" (or "/") count as commands, so notes to yourself
        # stay notes to yourself. Turn off if the chat is for JARVIS and nothing else.
        "require_wake": True,
        # Answer with a voice note as well as the text, like the bot in the video.
        "voice_replies": True,
        "poll_s": 1.2,
    },
    "talk": {
        # The hold-to-talk page for your phone (core/talk.py): hold the button, speak, hear the
        # answer. It is started - and restarted after sleep - by core/keeper.py, so the phone never
        # waits for someone to start JARVIS on the Mac.
        "enabled": False,
        "port": 8765,
        # 0.0.0.0 so your phone on the same wi-fi can reach it; the page is locked to a secret token.
        "host": "0.0.0.0",
        # Phones only allow the microphone on https, so JARVIS serves it with its own certificate.
        "https": True,
        # Also publish it through a tunnel at startup, so you can call from outside the house. The
        # address changes each time, so JARVIS messages you the new one on WhatsApp.
        "outside": False,
        # An address of your own that never changes (an ngrok free static domain, e.g.
        # "jarvis-shivam.ngrok-free.app"). Set this and the home-screen icon keeps working for good;
        # leave it empty and a fresh throwaway address is used each time.
        "address": "",
    },
    "whatsapp": {
        # WhatsApp without a browser (core/wacloud.py): Meta posts your messages to JARVIS and the
        # replies go back over the same API, so this works on a machine with no screen and with your
        # Mac switched off. The token is a credential: `jarvis setkey whatsapp`, never in here.
        "enabled": False,
        # The phone number ID from the Meta app (a long number, not your phone number).
        "phone_id": "",
        # Only these numbers may command JARVIS - yours. Empty means anyone who finds the number can.
        "allowed": [],
        # Any word you choose; Meta echoes it back once, when it first hooks up to the address.
        "verify": "jarvis",
    },
    "cloud": {
        # JARVIS in the cloud (cloud/worker.js) answers your phone whether or not this Mac is awake.
        # Anything that needs the Mac is left in a queue; this Mac picks those up whenever it's up.
        # The shared secret is a credential: `jarvis setkey cloud`, never in here.
        "enabled": False,
        "address": "",          # https://jarvis.<your-name>.workers.dev
        "poll_s": 20,
    },
    "desk": {
        # The full-screen interface (core/webui.py + ui/web): served on this Mac only, behind a
        # secret made fresh at startup. `jarvis desk` opens it in a native WebKit window.
        "port": 8766,
        # The interface opens with JARVIS, full screen, because that is the whole point of it.
        "open_at_start": True,
        # Filling the screen, but still a window: the three traffic lights stay, and it can sit
        # beside something else. Set this true for macOS fullscreen with no chrome at all.
        "fullscreen": False,
    },
    "memory": {
        "max_interactions": 5000,
        "recall_k": 3,
    },
    "agent": {
        # Multi-step tasks run an act-observe-adapt loop: do a step, read the real result,
        # decide the next. This caps how many steps it may take before it must finish.
        "max_steps": 5,
    },
    "apple": {
        # A reminder JARVIS sets lives in its own file and dies on this Mac. Apple's reminders arrive on
        # your phone and your watch, which is the whole reason people ask Siri for one. So a reminder
        # with a time on it is filed in both: JARVIS still speaks it here, and Apple still nudges you
        # wherever you are. Timers stay local - a 25-minute countdown does not belong in Reminders.
        "sync_reminders": True,
    },
    "soul": {
        # Who JARVIS is lives in markdown files it rewrites itself (core/soul.py), not in a string in
        # the source. The heartbeat is the quiet half-hourly pass that reads the journal back and keeps
        # MEMORY.md current (core/heartbeat.py); it writes that one file and no other.
        "heartbeat": True,
        "heartbeat_minutes": 30,
    },
    "self_edit": {
        # When JARVIS rewrites its own source, run the full test suite and roll back if it fails.
        # Turning this off removes the safety net - a broken self-edit could then stick.
        "run_tests": True,
        # Commit each successful self-edit to git (starting a repo if there isn't one), so every
        # change is a revertible commit. Needs git on PATH; skipped silently if it's missing.
        "git_commit": True,
    },
}

_MISSING = object()


def user_dir() -> Path:
    from .oslayer import user_data_dir  # platform-correct: %APPDATA% on Windows, ~/Library on macOS
    return user_data_dir()


def user_config_path() -> Path:
    return user_dir() / "config.json"


def parse_value(raw: str) -> Any:
    """JSON when possible. Also accepts [a,b] because PowerShell 5 strips the inner quotes."""
    text = raw.strip()
    try:
        return json.loads(text)
    except ValueError:
        pass
    if text.startswith("[") and text.endswith("]"):
        return [item.strip().strip("'\"") for item in text[1:-1].split(",") if item.strip()]
    return raw


def write_json_atomic(path: Path, data: Any) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _deep_merge(base: dict, patch: dict) -> dict:
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            _deep_merge(base[key], value)
        else:
            base[key] = copy.deepcopy(value)
    return base


def _lookup(tree: dict, dotted: str) -> Any:
    node: Any = tree
    for part in dotted.split("."):
        if not isinstance(node, dict) or part not in node:
            return _MISSING
        node = node[part]
    return node


def _env_overrides(environ) -> dict:
    out: dict = {}
    for name, raw in environ.items():
        if not name.upper().startswith("JARVIS_"):
            continue
        parts = [p.lower() for p in name[len("JARVIS_"):].split("__") if p]
        if not parts or parts[0] not in DEFAULTS:
            continue
        node = out
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = parse_value(raw)
    return out


def read_user_config() -> dict:
    try:
        data = json.loads(user_config_path().read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


class Settings:
    def __init__(self, data: dict, user: dict, env: dict):
        self.data = data
        self._user = user
        self._env = env

    def get(self, dotted: str, default: Any = None) -> Any:
        value = _lookup(self.data, dotted)
        return default if value is _MISSING else value

    def origin(self, dotted: str) -> str:
        if _lookup(self._env, dotted) is not _MISSING:
            return "environment"
        if _lookup(self._user, dotted) is not _MISSING:
            return "user config"
        return "default"


def load_settings(environ=None) -> Settings:
    user = read_user_config()
    env = _env_overrides(os.environ if environ is None else environ)
    data = _deep_merge(_deep_merge(copy.deepcopy(DEFAULTS), user), env)
    return Settings(data, user, env)


def set_user_value(dotted: str, value: Any) -> None:
    config = read_user_config()
    node = config
    parts = dotted.split(".")
    for part in parts[:-1]:
        child = node.get(part)
        if not isinstance(child, dict):
            child = node[part] = {}
        node = child
    node[parts[-1]] = value
    write_json_atomic(user_config_path(), config)


def unset_user_value(dotted: str) -> bool:
    config = read_user_config()
    node = config
    parts = dotted.split(".")
    for part in parts[:-1]:
        node = node.get(part)
        if not isinstance(node, dict):
            return False
    if parts[-1] not in node:
        return False
    del node[parts[-1]]
    write_json_atomic(user_config_path(), config)
    return True
