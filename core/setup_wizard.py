"""First-run setup: the one command a new copy of JARVIS is walked through.

`jarvis setup` exists because the old path to a working install was a README read end to end - find a
Python, install what you want, paste two keys, pull a model, grant permissions, enable startup - and
every one of those is a place to stop. The wizard asks the same questions in order, in one sitting, and
says what happens if you skip.

Two things it does that a README cannot:

* It **verifies each API key with a real call** instead of checking that a key is present. A revoked or
  wrong-project key looks identical to a good one everywhere else in JARVIS: `available()` only reports
  that a key is stored, so a dead key shows a tick in `jarvis doctor` and then fails at the first real
  request. Verifying at paste time is the difference between "that key is 403-denied, paste another"
  now and a silent fallback to the local model for weeks.
* It **warns when an environment variable shadows the key being pasted**. `keystore.get_key` prefers
  $GROQ_API_KEY over the stored key, so with a stale `export` in a shell profile a freshly pasted key is
  written, confirmed, and then never used.

Everything is injectable (`ask`, `ask_secret`, `out`, `runner`, `verifier`) so the whole flow can be
driven by tests without a terminal, a network or a real keystore.
"""
from __future__ import annotations

import getpass
import os
import platform
import shutil
import subprocess
import sys
from dataclasses import dataclass, field

from . import keystore
from .config import load_settings, user_config_path, user_dir

# Where each key comes from, and what you lose by skipping it. Only the providers a person can actually
# sign up for - `cloud`, `whatsapp` and `cloudflare` belong to the phone channels, which have their own
# setup and are offered separately at the end.
KEY_PROVIDERS = {
    "groq": ("console.groq.com/keys", "free, ~1,000 calls/day, ~500 tokens/s - the fast one"),
    "gemini": ("aistudio.google.com/apikey", "free, no card, ~15 calls/min - also does vision (photos, screen)"),
}
MIN_PYTHON = (3, 10)


def _key_problem(key: str) -> str | None:
    """Why a pasted key looks invalid, or None if it's plausible. Catches the Ctrl+V (^V / \\x16) mistake.

    Shared with `jarvis setkey`: a terminal that does not paste on Ctrl+V inserts a literal 0x16 instead,
    which otherwise gets stored as a key and fails much later with an opaque 401.
    """
    if not key:
        return "it was empty"
    if any(ord(c) < 0x20 for c in key):
        return "it contains control characters - Ctrl+V doesn't paste in a terminal; use Cmd+V or right-click"
    if len(key) < 12 or " " in key:
        return "it's too short or contains spaces"
    return None


def _fingerprint(value: str, keep: int = 7) -> str:
    """Show enough of a secret to spot a bad paste, without printing the whole thing."""
    n = len(value)
    if n <= keep + 4:
        return f"{n} chars (too short to mask safely)"
    return f"{n} chars, starts '{value[:keep]}', ends '{value[-3:]}'"


def verify_key(provider: str, settings=None, timeout_s: float = 25.0) -> tuple[bool, str]:
    """Send one tiny real request as `provider`. True with the reply, or False with why it failed.

    The key is read from the keystore the same way a real call reads it, so this tests the whole path -
    key, model name, base URL, project entitlement - not just that a string was saved.
    """
    from .llm_router import PROVIDERS, LLMError

    cls = PROVIDERS.get(provider)
    if cls is None:
        return False, f"unknown provider {provider!r}"
    settings = settings if settings is not None else load_settings()
    try:
        instance = cls(settings)
        instance.timeout = min(float(getattr(instance, "timeout", timeout_s)), timeout_s)
        instance.max_retries = 1  # a wrong key should fail now, not after four polite retries
        reply = instance.chat([{"role": "user", "content": "Reply with exactly: OK"}],
                              temperature=0.0, max_tokens=300)
    except LLMError as exc:
        return False, str(exc)
    except Exception as exc:  # a provider can raise anything on a malformed response; never crash setup
        return False, f"{type(exc).__name__}: {exc}"
    text = " ".join(str(reply).split())
    return True, text[:60] or "(empty reply)"


@dataclass
class Outcome:
    """What the wizard managed to set up, for the closing summary."""
    keys: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)


class SetupWizard:
    def __init__(self, ask=None, ask_secret=None, out=print, *, settings=None, runner=None,
                 verifier=None, show_keys=False, assume_no=False):
        self.ask = ask if ask is not None else input
        self._ask_secret = ask_secret
        self.out = out
        self.settings = settings if settings is not None else load_settings()
        self.runner = runner if runner is not None else self._run
        self.verify = verifier if verifier is not None else verify_key
        self.show_keys = show_keys      # paste visibly, for terminals where a hidden paste won't take
        self.assume_no = assume_no      # answer every optional step "no" (for a scripted install)
        self.result = Outcome()

    # -- terminal plumbing -------------------------------------------------

    def ask_secret(self, prompt: str) -> str:
        if self.show_keys:
            return self.ask(prompt).strip()
        if self._ask_secret is not None:
            return self._ask_secret(prompt).strip()
        return getpass.getpass(prompt).strip()

    def _run(self, command: list[str]) -> tuple[int, str]:
        """Run a command, returning its exit code and combined output."""
        try:
            done = subprocess.run(command, capture_output=True, text=True, timeout=1800)
        except (OSError, subprocess.SubprocessError) as exc:
            return 1, str(exc)
        return done.returncode, (done.stdout or "") + (done.stderr or "")

    def yes(self, question: str, default: bool = True) -> bool:
        if self.assume_no:
            return False
        suffix = "[Y/n]" if default else "[y/N]"
        answer = self.ask(f"{question} {suffix} ").strip().lower()
        if not answer:
            return default
        return answer[0] == "y"

    def heading(self, step: int, total: int, title: str) -> None:
        self.out("")
        self.out(f"== Step {step} of {total}: {title} ==")

    # -- the steps ---------------------------------------------------------

    def step_python(self) -> None:
        """Nothing here is fixable from inside Python, so this only reports."""
        version = sys.version_info
        self.out(f"  python     {platform.python_version()}  ({sys.executable})")
        self.out(f"  platform   {platform.system()} {platform.release()}")
        self.out(f"  data dir   {user_dir()}")
        if version < MIN_PYTHON:
            need = ".".join(str(p) for p in MIN_PYTHON)
            self.out(f"  [!] JARVIS needs Python {need}+. Install a newer one and run setup again.")
            self.result.problems.append(f"Python {platform.python_version()} is older than {need}")
            return
        try:
            import tkinter  # noqa: F401
            self.out("  [ok] tkinter present - the panel window will open")
        except Exception:
            # Not fatal: every command still works, you just lose the arc-reactor panel.
            self.out("  [!] no tkinter in this Python - the terminal works, the panel window won't open")
            self.result.notes.append("no tkinter: use `jarvis ask` / `jarvis chat`, not the panel")

    def step_dependencies(self) -> None:
        self.out("The assistant itself is standard library only - nothing to install to use it.")
        self.out("The extras are camera/vision and browser control (prebuilt wheels, no compiler).")
        if not self.yes("Install the optional extras now (requirements.txt)?", default=False):
            self.result.skipped.append("optional extras (install later: pip install -r requirements.txt)")
            return
        command = [sys.executable, "-m", "pip", "install", "--user", "-r", "requirements.txt"]
        self.out(f"  running: {' '.join(command)}")
        code, output = self.runner(command)
        if code == 0:
            self.out("  [ok] extras installed")
            return
        tail = "\n".join(output.strip().splitlines()[-4:])
        self.out(f"  [!] pip failed:\n{tail}")
        if "externally-managed-environment" in output:
            self.out("  That Python refuses --user installs. Either make a venv:")
            self.out("      python3 -m venv .venv && .venv/bin/pip install -r requirements.txt")
            self.out("  or re-run pip with --break-system-packages.")
        self.result.problems.append("optional extras did not install (JARVIS still runs without them)")

    def step_keys(self) -> None:
        self.out("JARVIS tries a cloud model first and falls back to a local one, so keys are optional -")
        self.out("but with none it is as clever as a 0.5B model. Both cloud tiers are free and need no card.")
        self.out("")
        for name, (where, blurb) in KEY_PROVIDERS.items():
            self.out(f"  {name:<8} {where:<30} {blurb}")
        self.out("")
        if not self.show_keys:
            self.out("Keys are pasted hidden - nothing appears as you paste, that is normal. Press Enter after.")
            self.out("Use Cmd+V on macOS, or right-click / Ctrl+Shift+V on Windows and Linux.")
        for name in KEY_PROVIDERS:
            self._one_key(name)

    def _one_key(self, provider: str) -> None:
        self.out("")
        env_name = keystore.ENV_VARS.get(provider, "")
        shadowed = bool(env_name and os.environ.get(env_name, "").strip())
        stored = keystore.stored_key(provider)
        if stored:
            self.out(f"-- {provider}: a key is already stored ({_fingerprint(stored)})")
        else:
            self.out(f"-- {provider}: no key stored")
        if shadowed:
            # The trap this exists for: get_key prefers the variable, so a pasted key is saved and ignored.
            self.out(f"   [!] ${env_name} is set in this shell and WINS over anything stored here.")
            self.out("       Whatever you paste now will be saved and then ignored until you unset it.")
            self.result.notes.append(f"${env_name} overrides the stored {provider} key - unset it or keep using it")

        question = f"   Paste a new {provider} key now?" if not stored else \
                   f"   Replace the stored {provider} key?"
        if not self.yes(question, default=not stored):
            if stored:
                self.out(f"   Kept the stored {provider} key (unverified).")
                self.result.keys.append(f"{provider} (kept existing)")
            else:
                self.out(f"   Skipped {provider}. Add it any time:  jarvis setkey {provider}")
                self.result.skipped.append(f"{provider} key")
            return

        for attempt in range(3):
            key = self.ask_secret(f"   {provider} API key: ")
            problem = _key_problem(key)
            if problem:
                self.out(f"   That didn't look like a key ({problem}).")
                if attempt < 2:
                    self.out("   Try again, or press Enter twice to skip.")
                    continue
                self.out(f"   Giving up on {provider}. Later:  jarvis setkey {provider} --show")
                self.result.skipped.append(f"{provider} key (bad paste)")
                return
            keystore.store_key(provider, key)
            self.out(f"   Stored ({_fingerprint(key)}). Checking it with a real call...")
            ok, detail = self.verify(provider, self.settings)
            if ok:
                self.out(f"   [ok] {provider} replied {detail!r}")
                self.result.keys.append(provider)
                return
            self.out(f"   [!] {provider} rejected it: {detail}")
            if attempt < 2 and self.yes("   Paste a different key?", default=True):
                continue
            # A stored key that does not work is worse than none: it looks healthy in `jarvis doctor`
            # and silently drops every request to the next provider in the chain.
            if self.yes(f"   Remove the {provider} key so JARVIS stops trying it?", default=True):
                keystore.clear_key(provider)
                self.out(f"   Removed. The chain will skip {provider}.")
                self.result.skipped.append(f"{provider} key (removed, did not work)")
            else:
                self.result.problems.append(f"the stored {provider} key does not work")
            return

    def step_local_model(self) -> None:
        from .llm_router import ollama_executable

        model = str(self.settings.get("llm.ollama.model", "") or "qwen2.5-coder:0.5b-instruct-q8_0")
        if ollama_executable() or shutil.which("ollama"):
            self.out("  [ok] Ollama is installed - this is the offline fallback that always answers.")
            self.out("  Make sure the model is pulled (about 531 MB, one time):")
            self.out(f"      ollama pull {model}")
            if self.yes("  Pull it now?", default=False):
                code, output = self.runner(["ollama", "pull", model])
                self.out("  [ok] model pulled" if code == 0 else
                         f"  [!] pull failed: {output.strip().splitlines()[-1] if output.strip() else code}")
            return
        self.out("  Ollama is not installed. Without it, JARVIS has no offline fallback: if a cloud key")
        self.out("  is missing or rate-limited, requests fail instead of answering locally.")
        if platform.system() == "Darwin":
            self.out("      brew install ollama   (then: ollama serve)")
        elif platform.system() == "Windows":
            self.out("      winget install -e --id Ollama.Ollama --scope user")
        else:
            self.out("      curl -fsSL https://ollama.com/install.sh | sh")
        self.out(f"      ollama pull {model}")
        self.result.skipped.append("Ollama (no offline fallback)")

    def step_permissions(self) -> None:
        from .permissions import CAPABILITIES, PermissionRegistry

        registry = PermissionRegistry()
        self.out(f"JARVIS can reach your computer, but not until you say so - all {len(CAPABILITIES)}")
        self.out("capabilities start at 'ask', so the first time each is used you get a prompt.")
        self.out("That is the safe default and you can leave it exactly as it is.")
        self.out("  See or change any of them:  jarvis permissions [capability] [allow|deny|ask]")
        if self.yes("Pre-allow the harmless read-only ones (open, read_files, network)?", default=False):
            for capability in ("open", "read_files", "network"):
                registry.set(capability, "allow")
            self.out("  [ok] open / read_files / network set to allow; everything else still asks.")
            self.result.notes.append("pre-allowed open, read_files, network")
        else:
            self.result.notes.append("all permissions left at 'ask'")

    def step_extras(self) -> None:
        self.out("Optional, each with its own command when you want it:")
        self.out("  jarvis google setup     read your Drive and Gmail (your own free OAuth client)")
        self.out("  jarvis setkey whatsapp  answer WhatsApp from your phone (Meta Cloud API token)")
        self.out("  jarvis config --set voice.enabled=true    say \"Jarvis, ...\" out loud")
        self.out("  jarvis autonomy on      let it act without asking first")
        if self.yes("Start JARVIS automatically at sign-in and keep it running?", default=False):
            code, output = self.runner([sys.executable, "jarvis.py", "startup", "enable"])
            self.out("  [ok] startup enabled" if code == 0 else f"  [!] could not enable startup: {output[-200:]}")
            if code == 0:
                self.result.notes.append("starts at sign-in (jarvis startup disable to undo)")
        else:
            self.result.skipped.append("start at sign-in (jarvis startup enable)")

    # -- driver ------------------------------------------------------------

    def run(self) -> int:
        steps = [("What you're running on", self.step_python),
                 ("Optional dependencies", self.step_dependencies),
                 ("API keys", self.step_keys),
                 ("The local model", self.step_local_model),
                 ("What it may do to your computer", self.step_permissions),
                 ("Everything else", self.step_extras)]
        self.out("JARVIS setup - six questions, every one of them skippable.")
        self.out("Nothing here is permanent: each step prints the command that changes it later.")
        try:
            for index, (title, step) in enumerate(steps, 1):
                self.heading(index, len(steps), title)
                step()
            self.summarise()
        except (EOFError, KeyboardInterrupt):
            # Ctrl+C or a piped stdin running out: keep whatever was stored, say where to resume.
            self.out("\n\nSetup stopped. Anything already saved is kept - re-run `jarvis setup` to finish.")
            return 1
        return 1 if self.result.problems else 0

    def summarise(self) -> None:
        self.out("")
        self.out("== Done ==")
        self.out(f"  keys working   {', '.join(self.result.keys) or 'none - local model only'}")
        if self.result.skipped:
            self.out(f"  skipped        {'; '.join(self.result.skipped)}")
        for note in self.result.notes:
            self.out(f"  note           {note}")
        for problem in self.result.problems:
            self.out(f"  [!] {problem}")
        self.out(f"  settings       {user_config_path()}")
        self.out("")
        self.out("Try it:")
        self.out("  jarvis doctor --live     check the whole chain end to end")
        self.out("  jarvis ask \"what can you do\"")
        self.out("  jarvis on                open the panel (Ctrl+Alt+J toggles it)")
