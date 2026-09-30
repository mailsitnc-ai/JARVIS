"""Generate a program/script/app or text file with the LLM, PROVE it runs, then save it.

This is how JARVIS "writes code" and "makes apps". The important part is verification: a generated
Python file isn't just syntax-checked, it is actually executed in a short smoke test. Startup faults
that used to only show up when you opened the app - NameError, ImportError, a bad attribute, a wrong
call - are caught here and repaired by the model in a loop before the file is ever written. Missing
packages are installed. Only code that starts cleanly gets saved.
"""
import re
import sys
from pathlib import Path

from core.pyverify import GUI as _GUI
from core import paths
from core.pyverify import SYSTEM as _SYSTEM
from core.pyverify import install_missing as _install_missing
from core.pyverify import smoke_run as _smoke_run
from core.pyverify import unfence as _unfence
from core.pyverify import verify_python as _verify_python

SKILL = {
    "name": "write_file",
    "description": ("Write a program, script, app, webpage or text file and save it, e.g. "
                    "'write a python snake game and save it as snake.py' or 'create an html landing page'."),
    "triggers": [
        r"\b(?:write|create|make|build|generate|code)\b[^.]*\b(?:script|program|app|application|game|"
        r"webpage|web\s*page|website|page|file|module|class|function|snippet|code|document|doc|note|"
        r"report|essay|paper|letter|story|readme|markdown|list)\b",
        r"\b(?:write|create|make|generate|save)\b[^.]*\btitled\b",
        r"\bsave\b[^.]*\b(?:as|to|in)\b[^.]*\.\w{1,5}\b",
    ],
    "version": 2,
    "origin": "builtin",
}

_FOLDERS = {
    "desktop": "Desktop", "documents": "Documents", "downloads": "Downloads",
    "pictures": "Pictures", "music": "Music", "videos": "Videos",
}
# "draw me a...", "generate an image of...", "make a logo" - a picture, not a file of text.
_WANTS_A_PICTURE = re.compile(
    r"\b(?:image|picture|photo|photograph|drawing|illustration|logo|icon|artwork|painting|render(?:ing)?|"
    r"poster|wallpaper|thumbnail|diagram|chart|graph)\b|\bdraw\s+(?:me\s+)?a\b", re.IGNORECASE)
# ...unless what is wanted is the code that makes it, which is squarely this skill's job.
_JUST_THE_CODE = re.compile(r"\b(?:script|program|code|\.py\b|python|html|css|javascript|notebook)\b",
                            re.IGNORECASE)

_CODE_EXT = {"py", "pyw", "html", "htm", "js", "ts", "css", "java", "c", "cpp", "cs", "rb", "go", "rs",
             "php", "sh", "ps1", "bat", "json", "md", "txt", "csv"}


def _auto_name(request):
    """Invent a sensible filename when the user didn't give one ('make a calculator app' -> calculator.py)."""
    low = request.strip().lower()
    ext = "py"
    if re.search(r"\b(?:html|web\s*page|website|landing\s*page)\b", low):
        ext = "html"
    elif re.search(r"\b(?:document|note|essay|report|letter|story|readme|paper|list)\b", low):
        ext = "txt"
    core = re.sub(r"^\s*(?:please\s+|can\s+you\s+|could\s+you\s+)?(?:make|create|build|write|generate|code|"
                  r"design|develop)\s+(?:me\s+)?(?:the|an|a)?\s+", "", low)
    core = re.split(r"\b(?:that|which|to|for|with|so|in|using)\b", core)[0]
    core = re.sub(r"\b(?:app|application|program|script|game|tool|python|simple|basic|little)\b", " ", core)
    words = re.findall(r"[a-z0-9]+", core)[:3]
    return f"{'_'.join(words) or 'app'}.{ext}"


def _target_path(request):
    """Work out the file path to save to (and its name), defaulting to the Desktop."""
    name = None
    named = re.findall(r"\b(?:as|named|called)\s+[\"']?([\w .\-]+?\.(\w{1,5}))[\"']?", request, re.IGNORECASE)
    if named:
        code = [n for n, ext in named if ext.lower() in _CODE_EXT]
        name = (code[0] if code else named[0][0]).strip()
    else:
        m = re.search(r"\b(?:as|named|called)\s+[\"']?([\w .\-]{1,40}?)[\"']?(?:\s|$)", request, re.IGNORECASE)
        if m:
            name = m.group(1).strip()
    if not name:   # "a document titled RESEARCH PAPER" -> RESEARCH PAPER.txt
        tm = re.search(r"\btitled?\s+[\"']?(.+?)[\"']?(?:\s+(?:with|and|to|in|containing|that|of|for)\b|[.,]|$)",
                       request, re.IGNORECASE)
        if tm:
            title = tm.group(1).strip()
            name = title if re.search(r"\.\w{1,5}$", title) else f"{title}.txt"

    folder = Path.home() / "Desktop"
    fm = re.search(rf"\b(?:to|in|on|into|under)\s+(?:my\s+|the\s+)?({paths.ABSOLUTE}|[\w .\-\\/]+)",
                   request, re.IGNORECASE)
    if fm:
        raw = fm.group(1).strip().rstrip(".")
        low = raw.lower()
        if low in _FOLDERS:
            folder = Path.home() / _FOLDERS[low]
        elif paths.is_absolute(raw) or ("/" in raw or "\\" in raw):
            p = Path(raw).expanduser()
            if p.suffix:  # a full file path was given
                return p, p.name
            folder = p
    if not name:
        name = _auto_name(request)   # no filename given -> invent one instead of nagging
    return folder / name, name


def _describe(request):
    """The part of the request that says WHAT to write."""
    text = re.sub(r"\b(?:and\s+)?save\s+(?:it|this|that)?\s*(?:as|to|in)\b.*$", "", request, flags=re.IGNORECASE)
    text = re.sub(r"\b(?:named|called)\s+[\"']?[\w .\-]+[\"']?", "", text, flags=re.IGNORECASE)
    return text.strip(" .") or request


def _python_exe():
    """The user's python.exe (never pythonw), so a console launcher actually shows a console."""
    exe = Path(sys.executable)
    return str(exe.with_name("python.exe")) if exe.name.lower() == "pythonw.exe" else str(exe)


def _write_launcher(target, actions):
    """Write a double-clickable launcher next to a console app so its window stays open. A .bat on
    Windows, a .command (made executable) on macOS, a .sh on Linux. Returns its filename."""
    from core.oslayer import IS_MAC, IS_WINDOWS
    if IS_WINDOWS:
        launcher = target.with_name(target.stem + ".bat")
        body = ("@echo off\r\n"
                f'cd /d "{target.parent}"\r\n'
                f'"{_python_exe()}" "{target.name}"\r\n'
                "echo.\r\n"
                "pause\r\n")
    else:
        launcher = target.with_name(target.stem + (".command" if IS_MAC else ".sh"))
        body = ("#!/bin/bash\n"
                f'cd "{target.parent}"\n'
                f'"{_python_exe()}" "{target.name}"\n'
                'echo\n'
                'read -n 1 -s -r -p "Press any key to close..."\n')
    result = actions.write_file(str(launcher), body)
    if not result.startswith(("Wrote", "Would")):
        return None
    if not IS_WINDOWS:
        try:
            import os
            os.chmod(launcher, 0o755)  # so it's double-clickable / runnable
        except OSError:
            pass
    return launcher.name


def run(request, context):
    # A Google Doc / Sheet / Drive request belongs to the google_docs/google_sheets skills, not a local file.
    if re.search(r"\bgoogle\s+docs?\b|\bgoogle\s+sheets?\b|\bspreadsheet\b|"
                 r"\b(?:in|to|on|from)\s+(?:my\s+)?(?:google\s+)?drive\b", request, re.IGNORECASE):
        return None
    # This skill writes text. It cannot draw, and a language model cannot hand back binary, so asking it
    # for a picture produces a file that is a picture only in its name: "generate an image of a soda can"
    # once became soda.png containing the model's own apology for being unable to do it. Decline, and let
    # the request go to something that can actually make one.
    if _WANTS_A_PICTURE.search(request) and not _JUST_THE_CODE.search(request):
        return None
    target, name = _target_path(request)
    if target is None:
        return "What filename should I save it as? e.g. 'write a python snake game and save it as snake.py'"
    if context.get("dry_run"):
        return f"Would generate and write {name}."

    ask = context.get("llm")
    if ask is None:
        return "I can't generate the file contents without a language model."
    prompt = (f"{_describe(request)}\n\nProduce the complete contents for the file named {name!r}. "
              "Return only the file contents.")
    content = _unfence(str(ask(prompt, system=_SYSTEM, temperature=0.2, max_tokens=3000)))
    if not content or content.startswith("[LLM unavailable"):
        return "I couldn't generate the file contents just now."

    from core.oslayer import IS_WINDOWS
    note = ""
    is_python = target.suffix.lower() in (".py", ".pyw")
    is_gui = False
    if is_python:                                       # generate -> verify it actually runs -> save
        content, note = _verify_python(name, content, context)
        is_gui = target.suffix.lower() == ".pyw" or bool(_GUI.search(content))
        # On Windows a GUI app double-clicks cleanly with no console if saved as .pyw; on macOS/Linux
        # a GUI .py runs fine under python3, so keep the .py extension there.
        if is_gui and target.suffix.lower() == ".py" and IS_WINDOWS:
            target = target.with_suffix(".pyw")
            name = target.name
            note += " (GUI app - saved as .pyw so it runs without a console)"

    actions = context["actions"]
    launcher = None
    if is_python and not is_gui:                        # console app: add a double-click launcher, written
        launcher = _write_launcher(target, actions)    # BEFORE the app so the app stays the "last file"
    result = actions.write_file(str(target), content)
    if not result.startswith(("Wrote", "Would")):
        return result  # a Blocked/denied message from the broker
    lines = content.count("\n") + 1
    summary = f"Wrote {name} ({lines} lines) to {target.parent}.{note}"
    if launcher:
        summary += f" Double-click {launcher} to run it (the window stays open)."
    elif target.suffix.lower() == ".pyw":
        summary += f" Double-click {name} to run it."
    if re.search(r"\b(?:open|run|launch|start|execute)\b", request, re.IGNORECASE):
        opened = (actions.run_python(str(target)) if target.suffix.lower() in (".py", ".pyw")
                  else actions.open_path(str(target)))
        return f"{summary} {opened}"
    return summary
