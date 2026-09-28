"""The window the new interface lives in.

Not Electron and not Chrome: this is the Mac's own WebKit through pywebview, which is a window and a
web view and nothing else - tens of megabytes rather than hundreds, which matters on 8 GB. The page
itself is served by core/webui.py from 127.0.0.1.

    jarvis desk            open it full screen
    jarvis desk --window   open it as an ordinary window (for side-by-side work)

If pywebview isn't installed it falls back to the default browser, so the interface is never
unreachable just because a package is missing.
"""
from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def address(timeout: float = 20.0) -> str:
    """Where the interface is being served. Asks the running JARVIS to put it up if it isn't."""
    from window_manager import ipc

    reply = ipc.send("desk", timeout=timeout)
    if isinstance(reply, dict) and reply.get("url"):
        return str(reply["url"])
    return ""


def in_browser(url: str, why: str = "") -> int:
    subprocess.run(["open", url], check=False)
    print(("Opened in your browser" + (f" ({why})" if why else "")) + ".")
    return 0


def in_our_bundle() -> bool:
    """Are we running as JARVIS.app? Then macOS already has the name and the icon."""
    try:
        from Foundation import NSBundle

        info = NSBundle.mainBundle().infoDictionary() or {}
        return str(info.get("CFBundleName") or "") == "JARVIS"
    except Exception:
        return False


def wear_the_face() -> None:
    """Give the window a name and a face in the Dock, instead of a bare python rocket.

    Launched through our bundle (the ordinary way - see ui/appbundle.py) there is nothing to do but
    ask for a Dock tile. Launched as a bare `python3` from a terminal, we do what can be done from
    inside the process: a name, and the reactor drawn at run time."""
    try:
        from AppKit import NSApplication, NSImage
        from Foundation import NSData, NSProcessInfo

        app = NSApplication.sharedApplication()
        app.setActivationPolicy_(0)            # a real app: Dock icon, cmd-tab, menu bar
        if in_our_bundle():
            return
        from core.talk import icon_png

        NSProcessInfo.processInfo().setProcessName_("JARVIS")
        drawn = icon_png(512)
        picture = NSImage.alloc().initWithData_(NSData.dataWithBytes_length_(drawn, len(drawn)))
        if picture is not None:
            app.setApplicationIconImage_(picture)
    except Exception:
        pass                                    # a missing icon is no reason not to open


def follow_the_work(window, url: str) -> None:
    """Keep the window in front for as long as JARVIS is working.

    The live card is no use if the task's own window lands on top of it - ask JARVIS to send a
    message and Chrome comes up over the whole thing, and you are watching a browser instead of
    watching JARVIS work. So while there is a picture to show, this window is raised above the
    others; when the work ends it drops back to being an ordinary window.

    Raised, not focused: nothing is activated and no keystroke is stolen, so whatever JARVIS is
    driving keeps the keyboard. Hand control never raises it at all - the whole point of hand
    control is the screen you are pointing at.
    """
    import json
    import threading
    import urllib.request

    head, _, key = url.partition("/?k=")
    feed = f"{head}/events?k={key}"

    def note(what: str) -> None:
        try:
            log = Path.home() / "Library/Logs/JARVIS-window.log"
            with log.open("a", encoding="utf-8") as fh:
                fh.write(f"{time.strftime('%H:%M:%S')} {what}\n")
        except Exception:
            pass

    raised = {"up": False}

    def across_spaces(on: bool) -> None:
        """Let the window follow you between desktops while it is raised.

        A window level only orders windows inside one Space. Ask JARVIS to send a message and Chrome
        comes up on whichever desktop Chrome lives on - if that is not this one, macOS takes you
        there, and JARVIS is not in that room at all however high its level. So while it is raised it
        joins every Space and is allowed over a full-screen app; when it drops, it goes back to being
        an ordinary window that belongs to one desktop."""
        try:
            import AppKit
            from PyObjCTools import AppHelper
            from webview.platforms.cocoa import BrowserView

            native = getattr(BrowserView.instances.get(window.uid), "window", None)
            if native is None:
                return
            behaviour = (AppKit.NSWindowCollectionBehaviorCanJoinAllSpaces
                         | AppKit.NSWindowCollectionBehaviorFullScreenAuxiliary) if on else \
                        AppKit.NSWindowCollectionBehaviorDefault
            AppHelper.callAfter(lambda: native.setCollectionBehavior_(behaviour))
        except Exception as exc:
            note(f"spaces={on} FAILED {exc!r}")

    def take_the_front() -> None:
        """Come forward as an ordinary window before letting go of the raised one.

        Whatever JARVIS just drove - Chrome, usually - is the active app by the time the work ends,
        so simply dropping the level hands it the screen and it appears in front of you the moment
        the job is done. You were watching JARVIS; you should still be watching JARVIS."""
        try:
            import AppKit
            from PyObjCTools import AppHelper

            AppHelper.callAfter(
                lambda: AppKit.NSApplication.sharedApplication().activateIgnoringOtherApps_(True))
        except Exception as exc:
            note(f"front FAILED {exc!r}")

    def raise_it(on: bool, why: str = "") -> None:
        if bool(on) == raised["up"]:
            return                     # nothing to change, and nothing worth writing down
        try:
            # Coming forward first, then dropping the level: the other way round leaves a moment
            # with nothing above the app that was being driven, which is the flash you see.
            # Not after hand control, though - there the screen was never ours to take back.
            if not on and why == "done":
                take_the_front()
            window.on_top = bool(on)
            across_spaces(bool(on))
            raised["up"] = bool(on)
            note(f"raised={on}{'' if on else ' (' + (why or 'cut') + ')'}")
        except Exception as exc:
            note(f"on_top={on} FAILED {exc!r}")

    def watch() -> None:
        note(f"watching {feed.split('?')[0]}")
        moaned = False          # say it once per outage, not once every three seconds
        while True:
            try:
                with urllib.request.urlopen(feed) as stream:
                    moaned = False
                    for raw in stream:
                        line = raw.decode("utf-8", "replace").strip()
                        if not line.startswith("data:"):
                            continue
                        try:
                            message = json.loads(line[5:].strip())
                        except ValueError:
                            continue
                        if message.get("kind") == "watch":
                            raise_it(message.get("on"), str(message.get("why") or ""))
            except Exception as exc:
                if not moaned:
                    note(f"feed dropped: {exc!r}")
                    moaned = True
                raise_it(False)        # the engine went away: don't leave the window pinned up
                time.sleep(3.0)

    threading.Thread(target=watch, name="jarvis-front", daemon=True).start()


def open_window(url: str, fullscreen: bool = False) -> int:
    """Show the interface in a native WebKit window. Returns 0 once it has been closed.

    Filling the screen is not the same as macOS fullscreen: a maximised window keeps the three
    traffic lights and can be put beside something else, which is the point of being a window."""
    try:
        import webview
    except ImportError:
        return in_browser(url, "install pywebview for the proper window: "
                               "python3 -m pip install --user pywebview")
    wear_the_face()
    window = webview.create_window("JARVIS", url, fullscreen=fullscreen, maximized=not fullscreen,
                                   width=1440, height=900, background_color="#05070c",
                                   frameless=False, easy_drag=False, text_select=True)
    follow_the_work(window, url)
    began = time.monotonic()
    webview.start(gui="cocoa")
    # A window that "closes" in the first moment never opened: the process has no session with the
    # window server (a detached or remote shell). Better a browser than a blank screen.
    if time.monotonic() - began < 2.0:
        return in_browser(url, "this terminal has no window session")
    return 0


def ask_jarvis_to_open(fullscreen: bool) -> bool:
    """Have the running JARVIS open the window. Its children inherit the screen; ours may not."""
    from window_manager import ipc

    reply = ipc.send("desk open" if fullscreen else "desk open window", timeout=10)
    return bool(isinstance(reply, dict) and reply.get("opened"))


def run(fullscreen: bool = False, viewer: bool = False) -> int:
    if not viewer and ask_jarvis_to_open(fullscreen):
        print("Opening JARVIS on your screen.")
        return 0
    url = address()
    if not url:
        print("JARVIS isn't running, so there is nothing to show yet. Start it with `jarvis on`.")
        return 1
    return open_window(url, fullscreen=fullscreen)


if __name__ == "__main__":
    raise SystemExit(run("--fullscreen" in sys.argv, viewer="--viewer" in sys.argv))
