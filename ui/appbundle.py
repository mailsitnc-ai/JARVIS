"""A bundle of our own, so the window is JARVIS in the Dock and not "Python".

macOS decides what to call a running app, and which icon to give it, from the bundle its executable
sits in. python.org's interpreter lives inside `Python.app`, so every window a plain `python3` opens
is labelled Python with a python rocket beside it - no amount of `setProcessName_` changes that.

The cure is a bundle whose executable IS the interpreter, reached through a symlink: Python still
finds its own standard library (it resolves the link for that), while CoreFoundation reports our
bundle, our name and our icon. The bundle is generated on the machine rather than committed, because
it points at wherever this Mac keeps its Python.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import zlib
from pathlib import Path

NAME = "JARVIS"
IDENTIFIER = "com.jarvis.window"
STAMP = "built.json"

PLIST = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" \
"http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleExecutable</key><string>{name}</string>
  <key>CFBundleName</key><string>{name}</string>
  <key>CFBundleDisplayName</key><string>{name}</string>
  <key>CFBundleIdentifier</key><string>{identifier}</string>
  <key>CFBundleIconFile</key><string>{name}</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleInfoDictionaryVersion</key><string>6.0</string>
  <key>CFBundleShortVersionString</key><string>2.0.0</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>LSUIElement</key><false/>
</dict></plist>
"""


def interpreter() -> Path:
    """The Python binary to point at, resolved past every stub and symlink in the way.

    Two traps. Our own launcher is a symlink, so asking a window that is already running where its
    interpreter lives must not produce a link to itself. And python.org's `bin/python3.x` is only a
    stub: it re-execs the binary inside `Python.app` to become GUI-capable, and that second exec
    throws away whatever bundle we started it from - so point straight at the real one.
    """
    here = Path(os.path.realpath(sys.executable))
    inner = Path(sys.prefix) / "Resources/Python.app/Contents/MacOS/Python"
    if inner.is_file():
        return Path(os.path.realpath(inner))
    return here


def icon() -> Path:
    return Path(__file__).resolve().parent / f"{NAME}.icns"


def home() -> Path:
    from core.config import user_dir

    return Path(user_dir()) / f"{NAME}.app"


def ours(app: Path) -> bool:
    """Is this a bundle we built? Anything else must never be deleted, whatever its name."""
    return app.name == f"{NAME}.app" and (app / "Contents/Resources" / STAMP).is_file()


def stamp_for(python: Path, icns: Path) -> dict:
    return {"python": str(python),
            "icon": int(icns.stat().st_mtime) if icns.is_file() else 0,
            "plist": zlib.crc32(PLIST.encode())}


def current(app: Path) -> dict:
    try:
        return json.loads((app / "Contents/Resources" / STAMP).read_text())
    except Exception:
        return {}


def build(app: Path, python: Path, icns: Path) -> Path:
    """Write the bundle from scratch. Returns the executable inside it."""
    if app.exists():
        if not ours(app):
            raise RuntimeError(f"{app} is not a bundle I made; refusing to replace it")
        shutil.rmtree(app)
    binaries, resources = app / "Contents/MacOS", app / "Contents/Resources"
    binaries.mkdir(parents=True)
    resources.mkdir(parents=True)
    (app / "Contents/Info.plist").write_text(PLIST.format(name=NAME, identifier=IDENTIFIER))
    (app / "Contents/PkgInfo").write_text("APPL????")
    launcher = binaries / NAME
    launcher.symlink_to(python)
    if icns.is_file():
        shutil.copy2(icns, resources / f"{NAME}.icns")
    (resources / STAMP).write_text(json.dumps(stamp_for(python, icns)))
    return launcher


def ensure() -> Path | None:
    """The interpreter to start the window with: ours if we can make it, otherwise None.

    Cheap when nothing has changed - one stat of a small JSON file - so callers may call it freely.
    """
    if sys.platform != "darwin":
        return None
    try:
        app, python, icns = home(), interpreter(), icon()
        launcher = app / "Contents/MacOS" / NAME
        if launcher.is_symlink() and current(app) == stamp_for(python, icns):
            return launcher
        return build(app, python, icns)
    except Exception:
        return None
