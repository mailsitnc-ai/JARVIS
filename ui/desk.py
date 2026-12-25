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


def jot(what: str) -> None:
    """One line in the window log. Never raises - nothing here is worth losing a window over."""
    try:
        log = Path.home() / "Library/Logs/JARVIS-window.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("a", encoding="utf-8") as fh:
            fh.write(f"{time.strftime('%H:%M:%S')} {what}\n")
    except Exception:
        pass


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

    note = jot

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


class Corner:
    """The small reactor that waits in the corner while the panel is away.

    A second window rather than a second process, because it has to be able to bring the first one
    back - and a window in another process cannot, short of asking JARVIS to open a new one, which
    would lose whatever was on screen. Both live in the one Cocoa event loop pywebview is already
    running.

    Closing the panel hides it rather than destroying it. That is a deliberate change to what the red
    traffic light means: the panel is a view onto an assistant that goes on running either way, so
    closing it should put it away, not end it. The ✕ on the corner reactor is the real quit, and it
    is there because a window with no way out is a trap.
    """

    SIZE = 132
    MARGIN = 26

    def __init__(self, url: str, panel):
        self.panel = panel
        self.window = None
        self.url = url.replace("/?k=", "/mini?k=") if "/?k=" in url else url
        self.showing = False
        self.on_quit = lambda: None          # replaced by open_window with the real one

    def _place(self):
        """Bottom-right of the main screen, inside the margin."""
        try:
            import webview

            screen = webview.screens[0]
            return (screen.width - self.SIZE - self.MARGIN,
                    screen.height - self.SIZE - self.MARGIN * 3)
        except Exception:
            return (1100, 700)

    def build(self):
        import webview

        x, y = self._place()
        self.window = webview.create_window(
            "JARVIS", self.url, width=self.SIZE, height=self.SIZE, x=x, y=y,
            frameless=True, easy_drag=True, resizable=False, on_top=True, hidden=True,
            # No background_color: pywebview only accepts a six-digit triplet, and an eight-digit
            # RGBA is refused outright. The see-through comes from transparent=True alone.
            transparent=True, shadow=False,
            js_api=_CornerAPI(self))
        jot(f"corner reactor built at {x},{y}")
        return self.window

    def show(self):
        if self.window is None or self.showing:
            return
        try:
            self.window.show()
            self.showing = True
            jot("corner reactor shown")
        except Exception as exc:
            jot(f"corner show FAILED {exc!r}")

    def hide(self):
        if self.window is None or not self.showing:
            return
        try:
            self.window.hide()
            self.showing = False
        except Exception as exc:
            jot(f"corner hide FAILED {exc!r}")

    def bring_the_panel_back(self):
        self.hide()
        try:
            self.panel.show()
            self.panel.restore()
        except Exception as exc:
            jot(f"restore FAILED {exc!r}")
        try:
            import AppKit
            from PyObjCTools import AppHelper

            AppHelper.callAfter(
                lambda: AppKit.NSApplication.sharedApplication().activateIgnoringOtherApps_(True))
        except Exception:
            pass


class _CornerAPI:
    """What the corner reactor's page is allowed to ask for. Two things, and no more."""

    def __init__(self, corner):
        self._corner = corner

    def open(self):
        self._corner.bring_the_panel_back()

    def quit(self):
        """Really quit - which means telling the panel to stop cancelling its own close first.

        Without that, destroying the panel runs `closing`, which hides it and shows the corner again,
        and the ✕ becomes a button that does nothing.
        """
        import webview

        try:
            self._corner.on_quit()
        except Exception:
            pass
        jot("corner reactor: quit")
        for window in list(getattr(webview, "windows", []) or []):
            try:
                window.destroy()
            except Exception:
                pass


def wire_the_corner(window, corner):
    """Make the panel and the corner reactor take turns. Returns the handlers, for tests.

    Four events and one rule: exactly one of the two is ever on screen. `shown` is wired to the same
    handler as `restored` because a window that is un-hidden does not always report a restore, and a
    panel that comes back while the corner is still up leaves two reactors glowing at each other.

    Closing is the interesting one. It hides the panel and cancels the close, so the red traffic light
    means "put it away" rather than "end it" - the assistant is running either way, and the corner is
    how you get back. A real quit comes from the corner's own ✕, which sets the flag first so that this
    handler stops cancelling.
    """
    quitting = {"for real": False}

    def panel_closing():
        if quitting["for real"]:
            return True
        try:
            window.hide()
        except Exception as exc:
            jot(f"hide FAILED {exc!r}")
            return True                 # could not hide, so let it close rather than trap him
        jot("panel put away")
        corner.show()
        return False                    # cancels the close

    def went_away():
        jot("panel minimised")
        corner.show()

    def came_back():
        jot("panel back")
        corner.hide()

    corner.on_quit = lambda: quitting.__setitem__("for real", True)
    window.events.closing += panel_closing
    window.events.minimized += went_away
    window.events.restored += came_back
    window.events.shown += came_back
    return {"closing": panel_closing, "minimized": went_away, "restored": came_back,
            "quitting": quitting}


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

    # The corner reactor: built hidden, shown whenever the panel goes away.
    corner = Corner(url, window)
    corner.build()
    wire_the_corner(window, corner)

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
