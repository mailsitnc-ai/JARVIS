"""The action broker: the single, controlled path skills use to affect the computer.

Skills never call subprocess, webbrowser or os.startfile themselves. They call the broker in
their context:

    context["actions"].open_app("notepad")
    context["actions"].open_url("https://example.com")
    context["actions"].screenshot()
    context["actions"].read_file(path) / write_file(path, text) / list_dir(path)
    context["actions"].run_command(["ipconfig"])

Two modes:
  dry_run   used during sandbox verification. Nothing touches the system; each call is recorded
            and a realistic placeholder is returned, so an action-skill can be verified safely.
  live      each call is gated. "allow" runs it, "deny" refuses, "ask" calls the confirmer
            (the panel's Allow/Always/Deny buttons, or a terminal prompt) and waits.

This module imports only the standard library and nothing else from JARVIS, so the sandbox
harness can load it by path and give verified skills the same (dry-run) broker.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
import webbrowser
from dataclasses import dataclass
from pathlib import Path

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_MAX_READ = 200_000

_OSLAYER = None


def _osl():
    """core.oslayer, loaded so it works both as a normal package import AND standalone in the sandbox
    (which runs this file by path under `python -I`, with nothing else from JARVIS importable). oslayer
    imports only the standard library, so loading it by path there is safe."""
    global _OSLAYER
    if _OSLAYER is not None:
        return _OSLAYER
    try:
        from . import oslayer as mod
    except Exception:
        import importlib.util
        spec = importlib.util.spec_from_file_location("jarvis_oslayer", Path(__file__).with_name("oslayer.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    _OSLAYER = mod
    return mod

# Runs a .py inside a console that stays open: shows the program's output, or its full traceback if it
# crashed, then waits for a keypress - so a script that finishes (or errors) doesn't just flash and vanish.
_HOLD_CONSOLE = (
    "import runpy,sys,traceback\n"
    "f=sys.argv[1]\n"
    "rc=0\n"
    "try:\n"
    "    runpy.run_path(f, run_name='__main__')\n"
    "except SystemExit as e:\n"
    "    rc=e.code if isinstance(e.code,int) else (0 if e.code is None else 1)\n"
    "except BaseException:\n"
    "    traceback.print_exc(); rc=1\n"
    "    print('\\n--- the program crashed (the error is above) ---')\n"
    "print('\\n[Finished with exit code %s. Press Enter to close this window...]' % rc)\n"
    "try:\n"
    "    input()\n"
    "except EOFError:\n"
    "    pass\n"
)

APPS = {
    "notepad": ("Notepad", ["notepad.exe"]),
    "calculator": ("Calculator", ["calc.exe"]),
    "calc": ("Calculator", ["calc.exe"]),
    "paint": ("Paint", ["mspaint.exe"]),
    "file explorer": ("File Explorer", ["explorer.exe"]),
    "explorer": ("File Explorer", ["explorer.exe"]),
    "task manager": ("Task Manager", ["taskmgr.exe"]),
    "command prompt": ("Command Prompt", ["cmd.exe"]),
    "cmd": ("Command Prompt", ["cmd.exe"]),
    "powershell": ("PowerShell", ["powershell.exe"]),
    "terminal": ("Terminal", ["wt.exe", "powershell.exe"]),
    "settings": ("Settings", ["ms-settings:"]),
    "control panel": ("Control Panel", ["control.exe"]),
    "snipping tool": ("Snipping Tool", ["snippingtool.exe"]),
    "chrome": ("Google Chrome", ["chrome.exe"]),
    "google chrome": ("Google Chrome", ["chrome.exe"]),
    "edge": ("Microsoft Edge", ["microsoft-edge:"]),
    "microsoft edge": ("Microsoft Edge", ["microsoft-edge:"]),
    "firefox": ("Firefox", ["firefox.exe"]),
    "word": ("Word", ["winword.exe"]),
    "excel": ("Excel", ["excel.exe"]),
    "powerpoint": ("PowerPoint", ["powerpnt.exe"]),
    "outlook": ("Outlook", ["outlook.exe"]),
    "spotify": ("Spotify", ["spotify.exe"]),
    "vs code": ("VS Code", ["code.cmd", "code"]),
    "vscode": ("VS Code", ["code.cmd", "code"]),
    "visual studio code": ("VS Code", ["code.cmd", "code"]),
}
FOLDERS = {name: name.capitalize() for name in ("downloads", "documents", "desktop", "pictures", "music", "videos")}
_URL = re.compile(r"(?:https?://)?[\w-]+(?:\.[\w-]+)+(?:/\S*)?", re.IGNORECASE)
# A safe pip package spec: a name, optionally with extras/version. No URLs, paths, flags or shell chars.
_VALID_PACKAGE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,60}(?:\[[A-Za-z0-9,_-]+\])?(?:[=<>!~]=?[\w.*+-]+)?$")

# Named web apps: "open google docs" should open the site, not look for an installed program.
WEB_APPS = {
    "google": "https://www.google.com", "google docs": "https://docs.google.com",
    "docs": "https://docs.google.com", "google sheets": "https://sheets.google.com",
    "sheets": "https://sheets.google.com", "google slides": "https://slides.google.com",
    "slides": "https://slides.google.com", "google drive": "https://drive.google.com",
    "drive": "https://drive.google.com", "gmail": "https://mail.google.com",
    "google mail": "https://mail.google.com", "google calendar": "https://calendar.google.com",
    "calendar": "https://calendar.google.com", "google maps": "https://maps.google.com",
    "maps": "https://maps.google.com", "google translate": "https://translate.google.com",
    "translate": "https://translate.google.com", "google photos": "https://photos.google.com",
    "youtube": "https://www.youtube.com", "gemini": "https://gemini.google.com",
    "chatgpt": "https://chatgpt.com", "claude": "https://claude.ai", "github": "https://github.com",
    "notion": "https://www.notion.so", "whatsapp": "https://web.whatsapp.com",
    "whatsapp web": "https://web.whatsapp.com", "spotify web": "https://open.spotify.com",
    "reddit": "https://www.reddit.com", "twitter": "https://x.com", "x": "https://x.com",
    "linkedin": "https://www.linkedin.com", "outlook": "https://outlook.live.com",
    "amazon": "https://www.amazon.com", "netflix": "https://www.netflix.com",
    "stack overflow": "https://stackoverflow.com", "stackoverflow": "https://stackoverflow.com",
}
# "on/in (my current/existing) chrome/edge/firefox/browser (window/tab)" is noise for what to open.
# Strip just that phrase, not whatever follows it (so a later clause like "... and find X" is kept for
# the planner). The determiner list is generous ("my current", "the same", "a new") so the user can
# phrase it naturally instead of matching an exact form.
_BROWSER_SUFFIX = re.compile(
    r"\s+(?:on|in|using|with|via|to)\s+"
    r"(?:(?:my|the|an?|this|that|existing|current|open|already[\s-]?open|same|new)\s+){0,3}"
    r"(?:google\s+chrome|microsoft\s+edge|chrome|edge|firefox|brave|browser)"
    r"(?:\s+(?:window|tab))?\b",
    re.IGNORECASE)


def strip_browser_suffix(text: str) -> str:
    return _BROWSER_SUFFIX.sub("", str(text)).strip()


_SITE_GUESS = re.compile(r"[a-z0-9][a-z0-9-]{1,30}", re.IGNORECASE)


def guess_site_url(name: str) -> str | None:
    """A bare, unknown one-word target ("toddle", "todoist", "canva") is almost always a website the
    user wants opened, so guess <name>.com. Only for a single clean brand-like token that isn't a
    local filename; anything with a space, slash, dot or file extension returns None (handled elsewhere)."""
    cleaned = strip_browser_suffix(str(name)).strip().strip(".!?").lower()
    if not cleaned or any(ch in cleaned for ch in " \t/\\.") or has_local_file_ext(cleaned):
        return None
    if not _SITE_GUESS.fullmatch(cleaned):
        return None
    return f"https://{cleaned}.com"


def _make_installed_packages_importable() -> None:
    """Put the user site-packages on sys.path so a just-installed package imports without a restart.

    A long-running process fixes sys.path at startup; the first --user install can create the user-site
    folder afterwards, so it wouldn't otherwise be importable until the process restarts.
    """
    try:
        import importlib
        import site

        user_site = site.getusersitepackages()
        if user_site and user_site not in sys.path and os.path.isdir(user_site):
            site.addsitedir(user_site)
        importlib.invalidate_caches()
    except Exception:
        pass


# Extensions that mean "a local file", so "open frenchjokes.py" is a FILE, not the website frenchjokes.py.
LOCAL_FILE_EXT = {
    "py", "pyw", "txt", "md", "rst", "log", "csv", "tsv", "json", "xml", "yaml", "yml", "ini", "cfg", "toml",
    "html", "htm", "css", "js", "ts", "jsx", "tsx", "c", "cpp", "h", "hpp", "cs", "java", "rb", "go", "rs",
    "php", "sql", "sh", "bat", "cmd", "ps1", "png", "jpg", "jpeg", "gif", "bmp", "svg", "webp", "ico", "pdf",
    "doc", "docx", "xls", "xlsx", "ppt", "pptx", "zip", "rar", "7z", "tar", "gz", "exe", "msi", "lnk",
    "mp3", "mp4", "wav", "avi", "mov", "mkv",
}


# Folders that organize_dir sorts files into, keyed by extension.
_FILE_CATEGORIES = {
    "Images": {"png", "jpg", "jpeg", "gif", "bmp", "svg", "webp", "ico", "tiff", "heic"},
    "Documents": {"pdf", "doc", "docx", "txt", "md", "rtf", "odt", "csv", "xls", "xlsx", "ppt", "pptx", "epub"},
    "Videos": {"mp4", "mkv", "avi", "mov", "wmv", "flv", "webm"},
    "Audio": {"mp3", "wav", "flac", "aac", "ogg", "m4a"},
    "Archives": {"zip", "rar", "7z", "tar", "gz", "iso"},
    "Installers": {"exe", "msi"},
    "Code": {"py", "js", "ts", "html", "css", "json", "c", "cpp", "java", "sh", "ps1", "bat"},
}


def _category_for(suffix: str) -> str:
    ext = str(suffix).lower().lstrip(".")
    for name, exts in _FILE_CATEGORIES.items():
        if ext in exts:
            return name
    return "Other"


def has_local_file_ext(name: str) -> bool:
    stem = str(name).strip().strip("\"'").split("/")[-1].split("\\")[-1]
    ext = stem.rsplit(".", 1)[-1].lower() if "." in stem else ""
    return ext in LOCAL_FILE_EXT


def web_url_for(name: str) -> str | None:
    """A URL for a named web app or a bare domain, else None."""
    cleaned = strip_browser_suffix(name).strip().strip(".!?").lower()
    if cleaned in WEB_APPS:
        return WEB_APPS[cleaned]
    # A bare local filename ("frenchjokes.py") is a file, not a website - don't URL-ify it.
    if "/" not in cleaned and not cleaned.startswith("http") and has_local_file_ext(cleaned):
        return None
    if _URL.fullmatch(cleaned):
        return cleaned if cleaned.startswith("http") else f"https://{cleaned}"
    return None


@dataclass
class ActionRequest:
    capability: str
    summary: str       # human sentence: "Open Google Chrome"
    details: str = ""  # the path, url or command line


class Blocked(RuntimeError):
    """The action was refused: denied by settings, or the user declined. Not a bug."""


def _normalize_decision(value) -> str:
    if value is True:
        return "once"
    if value in (False, None):
        return "deny"
    text = str(value).strip().lower()
    if text in ("once", "yes", "y", "allow", "ok"):
        return "once"
    if text in ("always", "a", "all"):
        return "always"
    return "deny"


# The sandbox harness loads this file BY PATH, as a standalone module with no package around it, so a
# relative import ANYWHERE in here - including inside a method, where it runs at call time - raises
# "attempted relative import with no known parent package", and the candidate skill gets blamed for an
# error it did not cause. Everything core/ this module needs is imported once, tolerantly, right here.
# (I made this mistake twice: once with artifacts, then again with paths an hour after fixing it.)
def _sibling(name):
    import importlib.util as _util

    spec = _util.spec_from_file_location(f"jarvis_{name}", Path(__file__).resolve().parent / f"{name}.py")
    module = _util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


try:
    from . import apple, artifacts, paths
except ImportError:                                  # loaded by path: no package to be relative to
    apple = _sibling("apple")
    artifacts = _sibling("artifacts")
    paths = _sibling("paths")


BIG_DOWNLOAD = 12 * 1024 * 1024   # a picture or a sound, not a film
# A real 1x1 PNG. Handed back for a binary fetch during dry-run verification, so a skill that downloads
# a picture and saves it is checked all the way to the file without touching the network.
TINY_PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000d4944415478"
    "9c6360000002000100ffff03000006000557bfabd40000000049454e44ae426082")


class ActionBroker:
    def __init__(self, *, dry_run=False, permissions=None, confirm=None, emit=None, pictures_dir=None,
                 state_dir=None, browser=None, browser_port=9222, browser_profile=None, request=""):
        self.written: list[Path] = []   # every file this broker wrote, in order
        self.request = str(request or "")   # what was asked, so a relative save lands where he said
        self.dry_run = dry_run
        self.permissions = permissions
        self.confirm = confirm           # callable(ActionRequest) -> "once" | "always" | "deny" | bool
        self.emit = emit                 # callable(stage, message) for progress lines
        self.pictures_dir = Path(pictures_dir) if pictures_dir else (Path.home() / "Pictures")
        self.state_dir = Path(state_dir) if state_dir else None  # where "last screenshot" is remembered
        self.browser = browser           # which browser to open URLs in ("chrome"/"edge"/path/None=OS default)
        self.browser_port = browser_port         # Chrome DevTools remote-debugging port for DOM control
        self.browser_profile = browser_profile   # dedicated Chrome profile dir (None -> default under APPDATA)
        self._chrome = None
        self.performed: list[ActionRequest] = []
        self.simulated: list[ActionRequest] = []
        self.blocked: list[ActionRequest] = []
        self._lnk_index: dict | None = None

    # ---- gating -------------------------------------------------------------------------------

    def _decide(self, req: ActionRequest) -> None:
        state = self.permissions.state(req.capability) if self.permissions else "ask"
        if state == "allow":
            return
        if state == "deny":
            self.blocked.append(req)
            raise Blocked(f"{req.summary}: blocked by your settings (allow it with: jarvis permissions {req.capability} allow)")
        decision = _normalize_decision(self.confirm(req) if self.confirm else None)
        if decision == "always":
            if self.permissions:
                self.permissions.set(req.capability, "allow")
            return
        if decision == "once":
            return
        self.blocked.append(req)
        raise Blocked(f"{req.summary}: you didn't approve it")

    def _gated(self, req: ActionRequest, produce, dry_value):
        if self.dry_run:
            self.simulated.append(req)
            return dry_value
        self._decide(req)
        result = produce()
        self.performed.append(req)
        if self.emit:
            self.emit("action", req.summary)
        return result

    # ---- open ---------------------------------------------------------------------------------

    def _launch(self, candidates) -> bool:
        return _osl().launch_candidates(candidates)

    def _app_paths_exe(self, key: str) -> str | None:
        """The registered path for <key>.exe, from the Windows App Paths registry."""
        try:
            import winreg
        except ImportError:
            return None
        subkey = rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{key}.exe"
        for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            try:
                with winreg.OpenKey(root, subkey) as handle:
                    value = winreg.QueryValueEx(handle, "")[0]
                    if value and Path(value).exists():
                        return value
            except OSError:
                continue
        return None

    def _start_menu_shortcut(self, key: str) -> str | None:
        """A Start Menu .lnk whose name matches, so installed apps (Antigravity, Spotify...) open."""
        if self._lnk_index is None:
            index: dict[str, str] = {}
            roots = [os.environ.get("APPDATA", ""), os.environ.get("PROGRAMDATA", "")]
            for base in roots:
                start = Path(base) / "Microsoft" / "Windows" / "Start Menu" / "Programs" if base else None
                if start and start.is_dir():
                    for lnk in start.rglob("*.lnk"):
                        index.setdefault(lnk.stem.lower(), str(lnk))
            self._lnk_index = index
        if key in self._lnk_index:
            return self._lnk_index[key]
        matches = [path for stem, path in self._lnk_index.items() if key in stem]
        matches.sort(key=lambda p: len(Path(p).stem))  # prefer the closest name
        return matches[0] if matches else None

    def _resolve_app(self, name: str):
        key = re.sub(r"\s+(?:app|application|program|browser)$", "", str(name).strip().lower())
        if _osl().IS_WINDOWS and key in APPS:  # APPS holds Windows exes/URIs; macOS resolves via oslayer
            return APPS[key]
        if key in FOLDERS:
            return f"{FOLDERS[key]} folder", [str(Path.home() / FOLDERS[key])]
        executable = shutil.which(key) or shutil.which(f"{key}.exe")
        if executable:
            return key, [executable]
        if self.dry_run:
            return None  # keep verification cheap and off the real filesystem
        registered = self._app_paths_exe(key)
        if registered:
            return key, [registered]
        shortcut = self._start_menu_shortcut(key)
        if shortcut:
            return Path(shortcut).stem, [shortcut]
        return None

    def open_app(self, name: str):
        """Open a known app, common folder, PATH program, or a named web app/site. None if unknown."""
        name = strip_browser_suffix(name)  # "google docs on my chrome" -> "google docs"
        resolved = self._resolve_app(name)
        if not resolved:
            # Asked in a dry run too. It only reads the filesystem - nothing is launched, the gate
            # below still returns "Would open ..." - and skipping it made every preview on a Mac
            # lie: "open safari" answered "Would open https://safari.com in your browser", which is
            # not what the real run does. Verification that checks a different thing from the one
            # that will happen is worse than no verification.
            if _osl().mac_app_exists(name):  # macOS app by display name (Safari, Notes...)
                label = name.strip().title()
                req = ActionRequest("open", f"Open {label}", details=name)

                def do_app():
                    if not _osl().open_app(name):
                        return f"I couldn't open {label}."
                    self.remember_focus("app", name)
                    return f"Opening {label}."

                return self._gated(req, do_app, f"Would open {label}.")
            url = web_url_for(name)  # google docs, gmail, youtube, a bare domain...
            if url is None:
                url = guess_site_url(name)  # "open toddle" -> https://toddle.com (unknown one-word name)
            return self.open_url(url) if url else None
        label, candidates = resolved
        req = ActionRequest("open", f"Open {label}", details=candidates[0])

        def do():
            if not self._launch(candidates):
                return f"I couldn't find {label} on this PC."
            if label.endswith(" folder"):
                self.remember_focus("folder", candidates[0])   # "open the folder" later reuses it
            else:
                self.remember_focus("app", name)
            return f"Opening {label}."

        return self._gated(req, do, f"Would open {label}.")

    def _browser_exe(self) -> str | None:
        """The executable for the preferred browser, so URLs open there (and reuse its window) instead of
        the OS default. None -> use the OS default (webbrowser)."""
        pref = str(self.browser or "").strip().lower()
        if pref in ("", "default", "system"):
            return None
        if pref.endswith(".exe") or "\\" in pref or "/" in pref:   # an explicit path
            return pref if Path(pref).exists() else None
        key = {"chrome": "chrome", "google chrome": "chrome", "edge": "msedge", "msedge": "msedge",
               "microsoft edge": "msedge", "firefox": "firefox", "brave": "brave"}.get(pref, pref)
        return shutil.which(f"{key}.exe") or shutil.which(key) or self._app_paths_exe(key)

    def open_url(self, url: str):
        url = url.strip()
        if not _URL.fullmatch(url):
            return f"That doesn't look like a web address: {url!r}"
        full = url if url.lower().startswith("http") else f"https://{url}"
        req = ActionRequest("open", f"Open {full} in your browser", details=full)

        def do():
            self.remember_focus("url", full)  # "open it again" / "share the link" -> this URL
            exe = self._browser_exe()
            if exe:                       # launch the chosen browser; if it's already open, this is a new tab
                try:
                    subprocess.Popen([exe, full], creationflags=_NO_WINDOW, close_fds=True)
                    return f"Opening {full}"
                except OSError:
                    pass
            webbrowser.open(full, new=2)  # fall back to the OS default browser
            return f"Opening {full}"

        return self._gated(req, do, f"Would open {full} in your browser.")

    def open_browser(self, url: str = "https://www.google.com/?newtab"):
        """Open the default browser, in a new tab."""
        return self.open_url(url)

    def open_path(self, path: str):
        target = Path(path).expanduser()
        req = ActionRequest("open", f"Open {target}", details=str(target))

        def do():
            if not target.exists():
                return f"There's nothing at {target}."
            _osl().open_path(str(target))
            is_image = target.suffix.lower().lstrip(".") in _FILE_CATEGORIES["Images"]
            self.remember_focus("image" if is_image else "file", target)
            return f"Opening {target}."

        return self._gated(req, do, f"Would open {target}.")

    def reveal(self, path: str):
        """Open the folder containing a file, with the file highlighted (Explorer /select)."""
        target = Path(path).expanduser()
        req = ActionRequest("open", f"Show {target.name} in its folder", details=str(target))

        def do():
            if not target.exists():
                return f"There's nothing at {target}."
            _osl().reveal_in_folder(str(target))
            return f"Showing {target.name} in {target.parent}."

        return self._gated(req, do, f"Would show {target} in its folder.")

    # ---- screen -------------------------------------------------------------------------------

    def _last_screenshot_file(self) -> Path | None:
        return (self.state_dir / "last_screenshot.txt") if self.state_dir else None

    def _remember_screenshot(self, path: Path) -> None:
        record = self._last_screenshot_file()
        if record is not None:
            try:
                record.write_text(str(path), encoding="utf-8")
            except OSError:
                pass

    def last_screenshot(self) -> Path | None:
        record = self._last_screenshot_file()
        try:
            saved = Path(record.read_text(encoding="utf-8").strip()) if record and record.is_file() else None
        except OSError:
            saved = None
        if saved and saved.is_file():
            return saved
        shots = sorted(self.pictures_dir.glob("JARVIS-*.png"), key=lambda p: p.stat().st_mtime) if self.pictures_dir.is_dir() else []
        return shots[-1] if shots else None

    def screenshot(self, path: str | None = None):
        target = Path(path).expanduser() if path else self.pictures_dir / f"JARVIS-{time.strftime('%Y%m%d-%H%M%S')}.png"
        req = ActionRequest("screen", "Capture the screen", details=str(target))

        def do():
            ok, err = _osl().screenshot(target)
            if not ok:
                return f"Screenshot failed: {err}"
            self._remember_screenshot(target)
            self.remember_focus("image", target)  # "open it" / "read the screenshot" -> this capture
            return f"Screenshot saved to {target}"

        return self._gated(req, do, f"Would capture the screen to {target}.")

    def glance(self):
        """One frame of the screen, in memory, for a question about what is on it.

        The same gate as a screenshot ('screen'), and none of the leavings: nothing is written to
        Pictures, nothing is remembered as "the last screenshot", and the bytes exist only for as
        long as the answer takes. Taken from beneath JARVIS's own window, so asking "what is this
        error" does not get you a description of JARVIS.

        Returns (bytes, "") or (None, why not).
        """
        req = ActionRequest("screen", "Look at the screen", details="not saved anywhere")

        def do():
            from core import livestream, webui

            desk = webui.desk()
            beneath = desk.under() if desk is not None else None
            return livestream.grab(beneath)

        if self.dry_run:
            self._gated(req, do, "Would look at the screen.")
            return None, "Would look at the screen."
        answer = self._gated(req, do, "Would look at the screen.")
        if isinstance(answer, (bytes, bytearray)):
            return bytes(answer), ""
        if answer is None:
            return None, "I couldn't get a picture of the screen."
        return None, str(answer)          # a refusal from the gate, in words

    # ---- camera -------------------------------------------------------------------------------

    def capture_camera(self, path: str | None = None) -> str:
        """Grab a single frame from the webcam and save it. Gated by 'camera' (never auto-allowed)."""
        target = Path(path).expanduser() if path else self.pictures_dir / f"JARVIS-cam-{time.strftime('%Y%m%d-%H%M%S')}.png"
        req = ActionRequest("camera", "Take a photo with the webcam", details=str(target))

        def do():
            _make_installed_packages_importable()
            try:
                import cv2  # noqa: F401
            except ImportError:
                self.install_package("opencv-python")  # gated by 'packages' (GUI build - needed for the gesture preview)
                _make_installed_packages_importable()
                try:
                    import cv2
                except ImportError:
                    return "I need the 'opencv-python' package for the camera and couldn't load it."
            osl = _osl()
            if osl.request_camera_access() is False:  # macOS: prompt for / verify camera permission
                return ("macOS is blocking camera access. Enable it in System Settings > Privacy & "
                        "Security > Camera (for JARVIS / Python), then try again.")
            cap = cv2.VideoCapture(0, osl.camera_backend(cv2))  # AVFoundation on macOS, DirectShow on Windows
            if not cap or not cap.isOpened():
                if cap:
                    cap.release()
                return "I couldn't open the webcam (is one connected / not in use by another app?)."
            frame = None
            for _ in range(6):            # let auto-exposure settle before grabbing
                ok, frame = cap.read()
            cap.release()
            if frame is None:
                return "The webcam opened but returned no image."
            target.parent.mkdir(parents=True, exist_ok=True)
            if not cv2.imwrite(str(target), frame):
                return f"Couldn't save the photo to {target}."
            self._remember_written(target)
            self.remember_focus("image", target)  # "open it" / "what's in the photo" -> this photo
            return f"Photo saved to {target}"

        return self._gated(req, do, f"Would take a webcam photo to {target}.")

    def start_gesture_control(self, runner, emit=None) -> str:
        """Begin watching the webcam for hand gestures. Gated by SENSITIVE 'camera' - only from an
        explicit command you approve, never a background task."""
        req = ActionRequest("camera", "Watch the webcam for hand gestures", details="hand control")

        def do():
            from core.gestures import start
            return start(runner, emit or self.emit)

        return self._gated(req, do, "Would start hand-gesture control.")

    def stop_gesture_control(self) -> str:
        from core.gestures import stop
        return stop()

    def record_video(self, path: str | None = None, seconds: float = 5) -> str:
        """Record a short webcam clip and save it. Gated by 'camera' (same privacy rule as photos)."""
        seconds = max(1, min(float(seconds or 5), 60))
        target = Path(path).expanduser() if path else self.pictures_dir / f"JARVIS-vid-{time.strftime('%Y%m%d-%H%M%S')}.mp4"
        req = ActionRequest("camera", f"Record a {int(seconds)}s webcam video", details=str(target))

        def do():
            _make_installed_packages_importable()
            try:
                import cv2
            except ImportError:
                self.install_package("opencv-python")  # gated by 'packages' (GUI build - needed for the gesture preview)
                _make_installed_packages_importable()
                try:
                    import cv2
                except ImportError:
                    return "I need the 'opencv-python' package for the camera and couldn't load it."
            osl = _osl()
            if osl.request_camera_access() is False:
                return ("macOS is blocking camera access. Enable it in System Settings > Privacy & "
                        "Security > Camera (for JARVIS / Python), then try again.")
            cap = cv2.VideoCapture(0, osl.camera_backend(cv2))
            if not cap or not cap.isOpened():
                if cap:
                    cap.release()
                return "I couldn't open the webcam (is one connected / not in use by another app?)."
            width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)) or 640
            height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)) or 480
            fps = cap.get(cv2.CAP_PROP_FPS)
            if not fps or fps <= 1 or fps > 120:      # many webcams report 0/garbage: calibrate briefly
                start = time.monotonic()
                counted = 0
                while time.monotonic() - start < 0.5:
                    if cap.read()[0]:
                        counted += 1
                fps = max(10.0, min(counted / 0.5 if counted else 20.0, 30.0))
            target.parent.mkdir(parents=True, exist_ok=True)
            writer = cv2.VideoWriter(str(target), cv2.VideoWriter_fourcc(*"mp4v"), fps, (width, height))
            if not writer.isOpened():
                cap.release()
                return f"Couldn't start the video writer for {target}."
            deadline = time.monotonic() + seconds
            frames = 0
            while time.monotonic() < deadline:
                ok, frame = cap.read()
                if not ok:
                    break
                writer.write(frame)
                frames += 1
            cap.release()
            writer.release()
            if not frames or not target.exists():
                return "The webcam opened but returned no video."
            self._remember_written(target)
            self.remember_focus("file", target)   # so "open it"/"open the video" finds this clip
            return f"Video saved to {target}"

        return self._gated(req, do, f"Would record a {int(seconds)}s webcam video to {target}.")

    # ---- browser (Chrome DevTools) ------------------------------------------------------------

    def _browser(self):
        """A cached ChromeController. Imported lazily so this module stays sandbox-loadable."""
        if getattr(self, "_chrome", None) is None:
            from core.browser import ChromeController
            self._chrome = ChromeController(port=int(self.browser_port or 9222),
                                            profile_dir=self.browser_profile, installer=self.install_package)
        return self._chrome

    def _browser_action(self, summary: str, capability_detail: str, work, dry_value: str) -> str:
        req = ActionRequest("browser", summary, details=capability_detail)

        def do():
            from core.browser import BrowserError
            controller = self._browser()
            try:
                controller.ensure()
                return work(controller)
            except BrowserError as exc:
                return f"Browser control failed: {exc}"

        return self._gated(req, do, dry_value)

    def browser_open(self, url: str) -> str:
        full = url if str(url).lower().startswith("http") else f"https://{url}"

        def work(c):
            c.navigate(full)
            self.remember_focus("url", c.current_url() or full)
            title = c.title()
            return f"Opened {title or full} — I can now read it, click and type on it." if title else f"Opened {full}."

        return self._browser_action(f"Open {full} in the controllable browser", full, work,
                                    f"Would open {full} in the controllable browser.")

    def browser_read(self, max_chars: int = 6000) -> str:
        def work(c):
            text = c.text(max_chars)
            return text or "The page has no readable text yet."

        return self._browser_action("Read the current web page", "reads the page's visible text", work,
                                    "[page text unavailable during verification]")

    def browser_click(self, target: str) -> str:
        def work(c):
            return f"Clicked '{target}'." if c.click(target) else f"I couldn't find '{target}' to click on the page."

        return self._browser_action(f"Click '{target}' on the page", target, work, f"Would click '{target}'.")

    def browser_type(self, text: str, selector: str | None = None, submit: bool = False) -> str:
        def work(c):
            if not c.type_text(text, selector, submit):
                return "I couldn't find a text box to type into on the page."
            return f"Typed '{text}'" + (" and submitted." if submit else ".")

        verb = "Type and submit" if submit else "Type"
        return self._browser_action(f"{verb} '{text}' on the page", text, work, f"Would type '{text}'.")

    def browser_run_js(self, expression: str) -> str:
        def work(c):
            value = c.evaluate(expression)
            return f"Result: {value}" if value is not None else "Ran the script (no value returned)."

        return self._browser_action("Run JavaScript on the page", expression[:120], work,
                                    "Would run JavaScript on the page.")

    def whatsapp_login(self) -> str:
        """One-time: open WhatsApp Web in JARVIS's Chrome so the user can scan the QR. Gated by 'browser'
        (it opens a page, it doesn't send anything). The session persists, so this is needed only once."""
        def work(c):
            return c.whatsapp_login(emit=self.emit)

        return self._browser_action("Open WhatsApp Web to link JARVIS's Chrome (one-time QR scan)",
                                    "web.whatsapp.com", work,
                                    "Would open WhatsApp Web for a one-time QR scan.")

    def send_message(self, app: str, to: str, message: str) -> str:
        """Send a chat message (WhatsApp / Google Chat) by driving the web app in JARVIS's Chrome. Gated by
        SENSITIVE 'message_send' - always asks first, showing the app, recipient and full message."""
        label = {"whatsapp": "WhatsApp", "chat": "Google Chat", "google_chat": "Google Chat"}.get(app, app)
        preview = f"{label} to {to}:\n\n{message}"
        req = ActionRequest("message_send", f"Send a {label} message to {to}", details=preview)

        def do():
            from core.browser import BrowserError
            try:
                controller = self._browser()
                if app == "whatsapp":
                    return controller.whatsapp_send(to, message)
                return controller.chat_send(to, message)
            except BrowserError as exc:
                return f"Couldn't send the {label} message: {exc}"

        return self._gated(req, do, f"Would send a {label} message to {to}.")

    def browser_screenshot(self, path: str | None = None) -> str:
        target = Path(path).expanduser() if path else self.pictures_dir / f"JARVIS-page-{time.strftime('%Y%m%d-%H%M%S')}.png"

        def work(c):
            c.screenshot(str(target))
            self._remember_screenshot(target)
            self.remember_focus("image", target)
            return f"Saved a screenshot of the page to {target}"

        return self._browser_action(f"Screenshot the page to {target}", str(target), work,
                                    f"Would screenshot the page to {target}.")

    # ---- files --------------------------------------------------------------------------------

    def read_file(self, path: str) -> str:
        target = Path(path).expanduser()
        req = ActionRequest("read_files", f"Read {target}", details=str(target))

        def do():
            if not target.is_file():
                return f"There's no file at {target}."
            return target.read_text(encoding="utf-8", errors="replace")[:_MAX_READ]

        return self._gated(req, do, "[file contents unavailable during verification]")

    # ---- keyboard (shortcuts, typing) ----------------------------------------------------------

    def run_shortcut(self, name: str, number=None) -> str:
        """Press a keyboard shortcut (tabs, apps, desktops, lock/sleep). Gated by 'run_command' - it
        drives the keyboard of whatever app is in front."""
        from core.shortcuts import press
        label = f"{name.replace('_', ' ')}{f' {number}' if number else ''}"
        req = ActionRequest("run_command", f"Press the {label} shortcut", details=label)
        return self._gated(req, lambda: press(name, number), f"Would press {label}.")

    def type_text(self, text: str) -> str:
        """Type text into whatever app is focused. Gated by 'run_command'."""
        text = str(text)
        req = ActionRequest("run_command", f"Type {len(text)} characters into the focused app",
                            details=text[:200])

        def do():
            ok = _osl().type_text(text)
            if not ok:
                return ("I couldn't type that - macOS needs JARVIS allowed in System Settings > Privacy & "
                        "Security > Accessibility.")
            short = text if len(text) <= 60 else text[:57] + "..."
            return f"Typed: {short}"

        return self._gated(req, do, f"Would type {text[:60]!r} into the focused app.")

    # ---- clipboard, file search, document text, apps (the "tools" skills) ----------------------

    def read_clipboard(self) -> str:
        req = ActionRequest("read_files", "Read your clipboard", details="clipboard")
        return self._gated(req, lambda: _osl().clipboard_get(), "[clipboard unavailable during verification]")

    def write_clipboard(self, text: str) -> str:
        req = ActionRequest("write_files", "Put the result on your clipboard", details=str(text)[:200])

        def do():
            return "Copied to your clipboard." if _osl().clipboard_set(str(text)) else "Couldn't set the clipboard."
        return self._gated(req, do, "Would copy the result to your clipboard.")

    def find_files(self, names=(), content=(), exts=(), days=None, limit: int = 10) -> list:
        what = " ".join([*names, *content, *exts]) or "files"
        req = ActionRequest("read_files", f"Search your files for {what}", details=f"days={days}")
        return self._gated(req, lambda: _osl().find_files(names, content, exts, days, limit), [])

    def read_document(self, path: str, max_chars: int = 60000) -> str:
        """Text of a document: PDF (pypdf), Word/RTF/Pages (macOS textutil), or any text file."""
        target = Path(path).expanduser()
        req = ActionRequest("read_files", f"Read {target.name}", details=str(target))

        def do():
            if not target.is_file():
                return f"There's no file at {target}."
            ext = target.suffix.lower()
            if ext == ".pdf":
                try:
                    from pypdf import PdfReader
                except ImportError:
                    self.install_package("pypdf")
                    _make_installed_packages_importable()
                    from pypdf import PdfReader
                reader = PdfReader(str(target))
                parts, total = [], 0
                for i, page in enumerate(reader.pages):
                    text = page.extract_text() or ""
                    parts.append(f"[page {i + 1}]\n{text}")
                    total += len(text)
                    if total > max_chars:
                        break
                return "\n".join(parts)[:max_chars]
            if ext in (".docx", ".doc", ".rtf", ".rtfd", ".odt", ".pages", ".html", ".htm") and \
                    _osl().IS_MAC:
                out = subprocess.run(["textutil", "-convert", "txt", "-stdout", str(target)],
                                     capture_output=True, text=True, timeout=60)
                return out.stdout[:max_chars] or f"I couldn't read text from {target.name}."
            return target.read_text(encoding="utf-8", errors="replace")[:max_chars]

        return self._gated(req, do, "[document contents unavailable during verification]")

    def reveal_file(self, path: str) -> str:
        target = Path(path).expanduser()
        req = ActionRequest("open", f"Show {target.name} in Finder", details=str(target))

        def do():
            _osl().reveal(target)
            self.remember_focus("file", target)
            return f"Showing {target.name}."
        return self._gated(req, do, f"Would show {target.name}.")

    def quit_app(self, name: str) -> str:
        """Ask an app to quit (it can still offer to save your work). Gated by 'run_command'."""
        req = ActionRequest("run_command", f"Quit {name}", details=name)

        def do():
            ok, err = _osl().quit_app(name)
            return f"Asked {name} to quit." if ok else f"Couldn't quit {name}{': ' + err if err else ''}."
        return self._gated(req, do, f"Would quit {name}.")

    def list_dir(self, path: str = ".") -> str:
        target = Path(path).expanduser()
        req = ActionRequest("read_files", f"List {target}", details=str(target))

        def do():
            if not target.is_dir():
                return f"There's no folder at {target}."
            entries = sorted(target.iterdir(), key=lambda p: (p.is_file(), p.name.lower()))
            listing = [f"{'[dir] ' if p.is_dir() else '      '}{p.name}" for p in entries[:200]]
            return "\n".join(listing) or "(empty folder)"

        return self._gated(req, do, "[folder listing unavailable during verification]")

    def write_file(self, path: str, text: str) -> str:
        target = self._save_target(path)
        # A .png that is a sentence is not a .png. Checked here, before the write and before the
        # permission prompt, because this is the one door every skill writes through - including the
        # ones that do not exist yet.
        wrong = artifacts.why_wrong(str(text).encode("utf-8", "replace"), target)
        if wrong:
            return wrong
        req = ActionRequest("write_files", f"Write {target}", details=f"{len(text)} characters")

        def do():
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(str(text), encoding="utf-8")
            self._remember_written(target)  # so "open it" / "run it" can find the file just made
            return f"Wrote {len(text)} characters to {target}."

        return self._gated(req, do, f"Would write {len(text)} characters to {target}.")

    def write_bytes(self, path: str, data) -> str:
        """Write raw bytes - a picture, a sound, a PDF. Gated by 'write_files', like any other write.

        Checked against the name first, exactly as write_file is: bytes that are not a PNG do not become
        a .png here either, and the message says so in terms the next draft can act on.
        """
        target = self._save_target(path)
        raw = bytes(data) if not isinstance(data, (bytes, bytearray)) else bytes(data)
        wrong = artifacts.why_wrong(raw, target)
        if wrong:
            return wrong
        req = ActionRequest("write_files", f"Write {target}", details=f"{len(raw)} bytes")

        def do():
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(raw)
            self._remember_written(target)
            return f"Wrote {len(raw)} bytes to {target}."

        return self._gated(req, do, f"Would write {len(raw)} bytes to {target}.")

    # ---- the rails Siri runs on (core/apple.py) ------------------------------------------------
    #
    # Here rather than in the skills, so the permission question is asked in the one place it is always
    # asked, and so a skill JARVIS writes for itself tomorrow can reach Reminders and Shortcuts without
    # being taught how. Reading is gated by 'apple'; sending a message and placing a call are gated by
    # their own sensitive capabilities, which autonomy deliberately does not blanket-allow.

    def _save_target(self, path: str) -> Path:
        """Where a write actually goes. A bare name is the dangerous case.

        "soda_can.png" with no folder on it lands wherever JARVIS happens to be running - which is its
        own source directory. A picture asked for "on my desktop" appeared inside the repository and the
        reply said it had been saved. It had been. Just not anywhere he would ever look.
        """
        return paths.save_target(path, self.request)

    def _apple(self, capability: str, summary: str, details: str, work, dry: str) -> str:
        if not apple.available():
            return "That's a Mac thing, sir, and this isn't one."
        req = ActionRequest(capability, summary, details=details)

        def do():
            ok, said = work()
            return said if isinstance(said, str) else str(said)

        return self._gated(req, do, dry)

    def apple_reminder(self, text: str, when=None, list_name: str = "") -> str:
        """Put a reminder where Siri would put it - so it arrives on his phone, not just this Mac."""
        stamp = f" for {when:%a %d %b %H:%M}" if when is not None else ""
        return self._apple("apple", f"Add a reminder: {text}", f"Apple Reminders{stamp}",
                           lambda: apple.add_reminder(text, when, list_name),
                           f"Would add \u201c{text}\u201d to your Apple Reminders{stamp}.")

    def apple_reminders_open(self) -> list:
        if not apple.available():
            return []
        req = ActionRequest("apple", "Read your Apple Reminders", details="reminders not yet done")
        out = self._gated(req, lambda: apple.reminders_open()[1], [])
        return out if isinstance(out, list) else []

    def apple_reminder_done(self, text: str) -> str:
        return self._apple("apple", f"Tick off the reminder: {text}", "Apple Reminders",
                           lambda: apple.complete_reminder(text),
                           f"Would tick off \u201c{text}\u201d in your Apple Reminders.")

    def apple_events(self, days: int = 1) -> list:
        if not apple.available():
            return []
        req = ActionRequest("apple", f"Read your calendar for the next {days} day(s)", details="Calendar")
        out = self._gated(req, lambda: apple.events(days)[1], [])
        return out if isinstance(out, list) else []

    def apple_event(self, title: str, start, minutes: int = 60, calendar: str = "") -> str:
        return self._apple("apple", f"Put {title} in your calendar", f"{start:%a %d %b %H:%M}",
                           lambda: apple.add_event(title, start, minutes, calendar),
                           f"Would put \u201c{title}\u201d in your calendar at {start:%a %d %b %H:%M}.")

    def imessage(self, to: str, body: str) -> str:
        """Text someone on iMessage. Sensitive: this asks every time, autonomy or not."""
        return self._apple("message_send", f"Send an iMessage to {to}", body[:300],
                           lambda: apple.send_imessage(to, body),
                           f"Would send \u201c{body[:60]}\u201d to {to} on iMessage.")

    def place_call(self, number: str) -> str:
        return self._apple("call", f"Ring {number}", "through your iPhone",
                           lambda: apple.place_call(number), f"Would ring {number}.")

    def music(self, action: str, query: str = "") -> str:
        what = f"{action} {query}".strip()
        return self._apple("apple", f"Music: {what}", "Apple Music",
                           lambda: apple.music(action, query), f"Would {what} in Apple Music.")

    def run_shortcut(self, name: str, text: str = "") -> str:
        """Run one of his Shortcuts - which is how JARVIS reaches HomeKit, Find My and the rest."""
        return self._apple("apple", f"Run the Shortcut \u201c{name}\u201d", text[:200] or "no input",
                           lambda: apple.run_shortcut(name, text), f"Would run the Shortcut \u201c{name}\u201d.")

    def organize_dir(self, path: str) -> str:
        """Sort the loose files in a folder into subfolders by type (Images, Documents, ...). Gated by write_files."""
        target = Path(path).expanduser()
        req = ActionRequest("write_files", f"Organize files in {target} by type", details=str(target))

        def do():
            if not target.is_dir():
                return f"There's no folder at {target}."
            categories = set(_FILE_CATEGORIES) | {"Other"}
            moved, used = 0, set()
            for entry in list(target.iterdir()):
                if entry.is_dir() or entry.name.startswith(".") or entry.name in categories:
                    continue
                if not entry.is_file():
                    continue
                cat = _category_for(entry.suffix)
                dest_dir = target / cat
                dest_dir.mkdir(exist_ok=True)
                dest = dest_dir / entry.name
                n = 1
                while dest.exists():                       # never overwrite: foo.txt -> foo (2).txt
                    dest = dest_dir / f"{entry.stem} ({n}){entry.suffix}"
                    n += 1
                try:
                    shutil.move(str(entry), str(dest))
                    moved += 1
                    used.add(cat)
                except OSError:
                    continue
            if not moved:
                return f"Nothing to organize in {target} (already tidy)."
            return f"Organized {moved} file(s) into {len(used)} folder(s) in {target}: {', '.join(sorted(used))}."

        return self._gated(req, do, f"Would sort the files in {target} into type folders.")

    def _last_written_file(self) -> Path | None:
        return (self.state_dir / "last_written.txt") if self.state_dir else None

    def _remember_written(self, path: Path) -> None:
        self.written.append(path)    # what this run actually put on disk, for checking afterwards
        record = self._last_written_file()
        if record is not None:
            try:
                record.write_text(str(path), encoding="utf-8")
            except OSError:
                pass
        self.remember_focus("file", path)

    def remember_focus(self, slot: str, value) -> None:
        """Record the concrete thing this turn touched (a file/image/url/app/folder) so a later
        "open it" / "the photo" resolves to it. Written as plain JSON with the stdlib only, so this
        module stays importable by the sandbox harness; core.focus.Focus reads the same file."""
        if not self.state_dir or slot not in ("file", "image", "url", "app", "folder") or not value:
            return
        path = self.state_dir / "focus.json"
        try:
            data = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
            if not isinstance(data, dict):
                data = {}
        except (OSError, ValueError):
            data = {}
        now = time.time()
        data[slot] = {"value": str(value), "ts": now}
        if slot == "image":
            data["file"] = {"value": str(value), "ts": now}
        try:
            tmp = path.with_name("focus.json.tmp")
            tmp.write_text(json.dumps(data), encoding="utf-8")
            tmp.replace(path)
        except OSError:
            pass

    def last_written(self) -> Path | None:
        """The most recent file JARVIS wrote (that still exists), or None."""
        record = self._last_written_file()
        try:
            saved = Path(record.read_text(encoding="utf-8").strip()) if record and record.is_file() else None
        except OSError:
            saved = None
        return saved if (saved and saved.exists()) else None

    # ---- network ------------------------------------------------------------------------------

    def http_request(self, url: str, method: str = "GET", headers: dict | None = None,
                     data=None, timeout: float = 20, binary: bool = False):
        """Fetch a URL / call an API. Text by default; `binary=True` returns the raw bytes.

        Until there was a binary option, every door out of JARVIS was a text door: a skill could fetch
        JSON and write a .txt, and that was the whole world. An image, a sound, a PDF - anything that is
        not characters - could not be brought in or put down, so "generate an image" could only ever end
        as a description of one. No amount of self-evolution fixes that; you cannot write bytes you have
        no way to hold.
        """

        import urllib.error
        import urllib.request

        url = str(url).strip()
        if not url.lower().startswith(("http://", "https://")):
            url = "https://" + url
        req = ActionRequest("network", f"Fetch {url}", details=method.upper())

        def do():
            body, hdrs = data, dict(headers or {})
            if isinstance(data, (dict, list)):
                import json as _json
                body = _json.dumps(data).encode("utf-8")
                hdrs.setdefault("Content-Type", "application/json")
            elif isinstance(data, str):
                body = data.encode("utf-8")
            request = urllib.request.Request(url, data=body, method=method.upper())
            request.add_header("User-Agent", "JARVIS/1.0")
            for key, value in hdrs.items():
                request.add_header(key, value)
            try:
                with urllib.request.urlopen(request, timeout=timeout) as resp:
                    raw = resp.read(BIG_DOWNLOAD if binary else 500_000)
                    return raw if binary else raw.decode("utf-8", "replace")
            except urllib.error.HTTPError as exc:
                note = f"HTTP {exc.code} from {url}: {exc.read(500).decode('utf-8', 'replace')}"
                return note.encode("utf-8") if binary else note
            except (urllib.error.URLError, OSError) as exc:
                note = f"Couldn't reach {url}: {getattr(exc, 'reason', exc)}"
                return note.encode("utf-8") if binary else note

        # Dry-run: valid-but-empty JSON so parsers don't crash, or a real 1x1 PNG so a skill that
        # fetches a picture and saves it can be verified end to end without going near the network.
        return self._gated(req, do, TINY_PNG if binary else "{}")

    def fetch(self, url: str) -> str:
        return self.http_request(url)

    # ---- google (drive + gmail) ---------------------------------------------------------------

    def _google_read(self, capability_summary: str, method: str, query: str) -> str:
        req = ActionRequest("google", capability_summary, details=query)

        def do():
            from core.google import GoogleAuth, GoogleClient, GoogleError  # lazy: keeps this file standalone

            auth = GoogleAuth()
            if not auth.is_connected():
                return "Google isn't connected yet. Run:  jarvis google login"
            try:
                return getattr(GoogleClient(auth), method)(query)
            except GoogleError as exc:
                return f"Google request failed: {exc}"

        return self._gated(req, do, "[Google unavailable during verification]")

    def search_drive(self, query: str) -> str:
        return self._google_read(f"Search your Google Drive for '{query}'", "search_drive", query)

    def search_gmail(self, query: str) -> str:
        return self._google_read(f"Search your Gmail for '{query}'", "search_gmail", query)

    def gmail_organize(self, query: str, action: str, label: str | None = None) -> str:
        """Organize inbox mail (archive / mark read / trash / label). Gated by 'google'. Never sends or
        permanently deletes."""
        summary = f"Gmail: {action} emails matching '{query}'" + (f" as '{label}'" if label else "")
        req = ActionRequest("google", summary, details=query)

        def do():
            from core.google import GoogleAuth, GoogleClient, GoogleError

            auth = GoogleAuth()
            if not auth.is_connected():
                return "Google isn't connected yet. Run:  jarvis google login"
            try:
                return GoogleClient(auth).gmail_organize(query, action, label)
            except GoogleError as exc:
                return f"Google request failed: {exc}"

        return self._gated(req, do, f"Would {summary}.")

    def search_docs(self, query: str) -> str:
        return self._google_read(f"Search your Google Docs for '{query}'", "search_docs", query)

    def read_doc(self, name: str) -> str:
        return self._google_read(f"Read the Google Doc '{name}'", "read_doc", name)

    def create_doc(self, title: str, content: str = "") -> str:
        req = ActionRequest("google", f"Create a Google Doc '{title}'", details=f"{len(content)} chars")

        def do():
            from core.google import GoogleAuth, GoogleClient, GoogleError
            auth = GoogleAuth()
            if not auth.is_connected():
                return "Google isn't connected yet. Run:  jarvis google login"
            try:
                link = GoogleClient(auth).create_doc(title, content)
                return f"Created the Google Doc '{title}': {link}"
            except GoogleError as exc:
                if any(s in str(exc).lower() for s in ("insufficient", "scope", "403")):
                    return "I need the Docs permission - re-run:  jarvis google login  (then try again)."
                return f"Couldn't create the doc: {exc}"

        return self._gated(req, do, f"Would create a Google Doc '{title}'.")

    def append_to_doc(self, name: str, text: str) -> str:
        req = ActionRequest("google", f"Add text to the Google Doc '{name}'", details=text[:200])

        def do():
            from core.google import GoogleAuth, GoogleClient, GoogleError
            auth = GoogleAuth()
            if not auth.is_connected():
                return "Google isn't connected yet. Run:  jarvis google login"
            try:
                link = GoogleClient(auth).append_to_doc(name, text)
                return f"Added to '{name}': {link}" if link.startswith("http") else link
            except GoogleError as exc:
                if any(s in str(exc).lower() for s in ("insufficient", "scope", "403")):
                    return "I need the Docs permission - re-run:  jarvis google login  (then try again)."
                return f"Couldn't edit the doc: {exc}"

        return self._gated(req, do, f"Would add text to the Google Doc '{name}'.")

    def search_sheets(self, query: str) -> str:
        return self._google_read(f"Search your Google Sheets for '{query}'", "search_sheets", query)

    def read_sheet(self, name: str, cell_range: str = "A1:Z50") -> str:
        req = ActionRequest("google", f"Read the Google Sheet '{name}' ({cell_range})", details=cell_range)

        def do():
            from core.google import GoogleAuth, GoogleClient, GoogleError
            auth = GoogleAuth()
            if not auth.is_connected():
                return "Google isn't connected yet. Run:  jarvis google login"
            try:
                return GoogleClient(auth).read_sheet(name, cell_range)
            except GoogleError as exc:
                return f"Couldn't read the sheet: {exc}"

        return self._gated(req, do, "[Google unavailable during verification]")

    def _sheet_write(self, summary, method, *args):
        req = ActionRequest("google", summary, details="")

        def do():
            from core.google import GoogleAuth, GoogleClient, GoogleError
            auth = GoogleAuth()
            if not auth.is_connected():
                return "Google isn't connected yet. Run:  jarvis google login"
            try:
                return getattr(GoogleClient(auth), method)(*args)
            except GoogleError as exc:
                if any(s in str(exc).lower() for s in ("insufficient", "scope", "403")):
                    return "I need the Sheets permission - re-run:  jarvis google login  (then try again)."
                return f"Couldn't update the sheet: {exc}"

        return self._gated(req, do, f"Would {summary}.")

    def create_sheet(self, title: str) -> str:
        return self._sheet_write(f"create a Google Sheet '{title}'", "create_sheet", title)

    def write_sheet(self, name: str, cell_range: str, values: list) -> str:
        return self._sheet_write(f"write to '{name}' {cell_range}", "write_sheet", name, cell_range, values)

    def append_row(self, name: str, values: list) -> str:
        return self._sheet_write(f"add a row to '{name}'", "append_row", name, values)

    def my_gmail_address(self) -> str | None:
        """The signed-in account's own address (for 'send it to myself'). Read-only, gated by 'google'."""
        if self.dry_run:
            return None
        try:
            self._decide(ActionRequest("google", "Look up your Gmail address", details=""))
            from core.google import GoogleAuth, GoogleClient
            auth = GoogleAuth()
            return GoogleClient(auth).my_address() if auth.is_connected() else None
        except Exception:
            return None

    def gmail_send(self, to: str, subject: str, body: str) -> str:
        """Send an email from the user's Gmail. Gated by SENSITIVE 'email_send' - always asks first (even
        under autonomy), showing the recipient, subject and full body. Never permanently deletes anything."""
        preview = f"To: {to}\nSubject: {subject or '(no subject)'}\n\n{body or ''}"
        req = ActionRequest("email_send", f"Send an email to {to}", details=preview)

        def do():
            from core.google import GoogleAuth, GoogleClient, GoogleError

            auth = GoogleAuth()
            if not auth.is_connected():
                return "Google isn't connected yet. Run:  jarvis google login"
            try:
                GoogleClient(auth).gmail_send(to, subject, body)
                return f"Sent the email to {to}."
            except GoogleError as exc:
                if "insufficient" in str(exc).lower() or "scope" in str(exc).lower() or "403" in str(exc):
                    return ("I don't have permission to send yet - the send scope was just added. Re-run:  "
                            "jarvis google login  (then try again).")
                return f"Couldn't send the email: {exc}"

        return self._gated(req, do, f"Would send an email to {to} (subject: {subject or '(no subject)'}).")

    # ---- packages -----------------------------------------------------------------------------

    def install_package(self, name: str) -> str:
        """pip-install a Python package so an evolved skill can use it. Gated by 'packages'."""
        name = str(name).strip()
        if not _VALID_PACKAGE.match(name):
            return f"Refusing to install a suspicious package name: {name!r}"
        req = ActionRequest("packages", f"Install the Python package '{name}'", details="pip install")

        def do():
            args = [sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "--no-input"]
            if sys.prefix == sys.base_prefix:  # not in a venv -> install into the user site
                args.append("--user")
            args.append(name)
            try:
                proc = subprocess.run(args, capture_output=True, text=True, timeout=240, creationflags=_NO_WINDOW)
            except (OSError, subprocess.TimeoutExpired) as exc:
                return f"Couldn't install {name}: {exc}"
            if proc.returncode == 0:
                _make_installed_packages_importable()  # so the running process can import it right away
                return f"Installed {name}."
            return f"Couldn't install {name}: {(proc.stderr or proc.stdout).strip()[-300:]}"

        return self._gated(req, do, f"Would install {name}.")

    # ---- notify -------------------------------------------------------------------------------

    def notify(self, message: str, title: str = "JARVIS") -> str:
        """Pop up a message box on the user's screen. Gated by 'notify'.

        Runs the dialog in a detached PowerShell process so it appears immediately, doesn't block the
        caller, and survives even a one-shot CLI process exiting.
        """
        message, title = str(message), str(title)
        req = ActionRequest("notify", f"Show a popup: {title}", details=message[:200])

        def do():
            ok, err = _osl().notify(message, title)
            if not ok:
                return f"Couldn't show the popup: {err}"
            return f"Popup shown: {title}"

        return self._gated(req, do, f"Would show a popup titled {title!r}.")

    # ---- commands -----------------------------------------------------------------------------

    def run_python(self, path: str) -> str:
        """Actually RUN a Python file: a .pyw as a windowless GUI, a .py in a console that STAYS OPEN
        (shows its output, or the full traceback if it crashes, then waits for a keypress). Gated run_command."""
        target = Path(path).expanduser()
        req = ActionRequest("run_command", f"Run {target.name}", details=str(target))

        def do():
            os_layer = _osl()
            ok, err = os_layer.launch_python(target, gui=os_layer.is_gui_python(target))
            if not ok:
                return f"Couldn't run {target.name}: {err}"
            return f"Running {target.name}."

        return self._gated(req, do, f"Would run {target.name}.")

    def run_command(self, args, cwd: str | None = None, timeout: float = 60) -> str:
        if isinstance(args, str):
            args = [args]
        args = [str(a) for a in args]
        req = ActionRequest("run_command", f"Run: {' '.join(args)}", details=cwd or "")

        def do():
            try:
                proc = subprocess.run(args, cwd=cwd, capture_output=True, text=True,
                                      timeout=timeout, creationflags=_NO_WINDOW)
            except FileNotFoundError:
                return f"Command not found: {args[0]}"
            except subprocess.TimeoutExpired:
                return f"Command timed out after {timeout:.0f}s."
            output = (proc.stdout or "").strip() or (proc.stderr or "").strip()
            return output[:2000] or f"Command finished (exit code {proc.returncode})."

        return self._gated(req, do, "[command output unavailable during verification]")
