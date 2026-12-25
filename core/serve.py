"""JARVIS with no screen.

`jarvis serve` runs this: the engine, the channels your phone talks to, and nothing at all that needs
a desktop - no window, no hotkey, no microphone on this machine, no camera. It is what runs on the
always-on machine (a small cloud box, or a spare laptop in a corner), so your phone is answered
whether or not your Mac is awake.

What it keeps from the panel: the same `Jarvis` engine and the same skills, the control port so
`jarvis ask`/`jarvis stop` still work, and the phone channels with the same supervisor that puts them
back when they fall over. What it cannot do is anything that lives on your Mac - those requests are
kept and handed to the Mac when it next checks in.
"""
from __future__ import annotations

import logging
import os
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

log = logging.getLogger("jarvis.serve")

STOP = threading.Event()


class Headless:
    """The engine, wired for a machine with nobody sitting at it."""

    def __init__(self, settings=None):
        from core.config import load_settings

        self.settings = settings or load_settings()
        self.jarvis = None
        self.viewer = None          # the interface window, when one is open
        self.listeners: list = []   # the global shortcuts
        self.heard: dict = {}       # how many times each shortcut has actually arrived
        self.started = time.time()

    # ---- the engine ------------------------------------------------------------------------------
    def boot(self) -> None:
        from core.orchestrator import Jarvis

        def engine_event(stage, message):
            log.info("%s: %s", stage, message)
            try:
                from core import webui
                webui.step(stage, message)     # shown live under whatever task is running
            except Exception:
                pass

        try:
            from core import soul

            soul.ensure()       # its own files, seeded from the shipped defaults on a first run
        except Exception as exc:
            log.warning("soul unavailable: %s", exc)
        self.jarvis = Jarvis(on_event=engine_event, confirm=self.confirm)
        for filename, error in self.jarvis.registry.errors.items():
            log.warning("skill %s failed to load: %s", filename, error)
        log.info("engine up with %d skills", len(self.jarvis.registry.skills))

    def ask(self, text: str) -> str:
        """Run one request and give back the words to send back. Used by every channel."""
        if self.jarvis is None:
            return "I'm still starting up, sir - try again in a moment."
        try:
            reply, job = self.jarvis.submit(text)
            if job is not None:          # a new skill is being built; the caller can wait for it
                reply = job()
            answer = str(getattr(reply, "text", reply))   # a Reply carries more than the words
        except Exception as exc:
            log.exception("request failed: %s", text)
            return f"That went wrong, sir: {exc}"
        log.info("asked %r -> %s", text, answer[:200])
        self.write_down(text, answer)
        return answer

    @staticmethod
    def write_down(asked: str, answer: str) -> None:
        """Write it down. Every channel comes through `ask`, so this is the one place that sees
        everything - the screen, the phone, a voice note, a job the cloud handed over."""
        try:
            from core import journal

            journal.note(asked, answer)
        except Exception:
            pass                       # a journal that fails must never lose you the answer

    def confirm(self, req) -> str:
        """Ask whoever can answer: the phone that sent the request, or the person at the screen.
        If neither is there it is refused - silently doing risky things unattended is worse."""
        try:
            from core import remote
            channel = remote.current()
            if channel is not None:
                return channel.confirm(req)
        except Exception:
            pass
        try:
            from core import webui
            if webui.running():
                return webui.confirm(req)
        except Exception:
            pass
        log.info("refused %s - no one here to approve it", getattr(req, "summary", req))
        return "deny"

    # ---- the control port ------------------------------------------------------------------------
    def on_command(self, command: str) -> dict:
        """`jarvis ping`, `jarvis stop`, `jarvis do "..."` - the same control channel the panel has,
        so the keeper and the command line work here exactly as they do on the Mac."""
        command = (command or "").strip()
        head, _, rest = command.partition(" ")
        head = head.lower()
        if head in ("run", "ask", "do"):
            request = rest.strip()
            if not request:
                return {"ok": False, "error": "nothing to run"}
            threading.Thread(target=self.ask, args=(request,), daemon=True).start()
            return {"ok": True, "queued": request}
        if command.startswith("desk open"):
            self.summon()
            return {"ok": True, "opened": True}
        if head == "desk":
            from core import webui
            return {"ok": True, "url": webui.url() or webui.start()}
        if head == "page":
            from core import skillpages, webui

            name = rest.strip().lower()
            if not name:
                return {"ok": True, "pages": skillpages.listed()}
            if not skillpages.exists(name):
                return {"ok": False, "error": f"'{name}' has no page of its own",
                        "pages": skillpages.listed()}
            webui.start()                 # the page needs the server the desk runs on
            return {"ok": True, "url": webui.page_url(name)}
        if head == "ping":
            return {"ok": True, "pid": os.getpid(), "headless": True,
                    "up_for": int(time.time() - self.started)}
        if head in ("quit", "exit", "stop"):
            STOP.set()
            return {"ok": True}
        if head in ("show", "toggle"):
            self.summon()
            return {"ok": True, "opened": True}
        if head == "hide":
            return {"ok": True, "note": "close the window yourself, sir - it is a window"}
        if head == "interrupt":
            self.interrupt()
            return {"ok": True}
        if head in ("clear", "reset", "refresh"):
            self.forget()
            return {"ok": True}
        if head == "shortcuts":
            return self.shortcut_check()
        return {"ok": False, "error": f"unknown command {command!r}"}

    # ---- the channels ----------------------------------------------------------------------------
    def channels(self) -> None:
        """Start whatever this machine is meant to answer on, and keep it up."""
        from core import keeper, remote, talk

        def note(text: str) -> None:
            log.info("phone: %s", text)

        try:
            from core import webui
            webui.configure(self.ask, settings=self.settings)
            note(f"interface at {webui.start()}")
        except Exception as exc:
            note(f"interface unavailable: {exc}")
        started = keeper.cloud(self.settings, self.ask)
        if started:
            note(started)
        remote.configure(self.ask, emit=note, settings=self.settings)
        talk.configure(self.ask, emit=note, settings=self.settings)
        if self.settings.get("whatsapp.enabled", False):
            from core import wacloud
            channel = wacloud.configure(self.ask, self.settings, emit=note)
            if channel is None:
                log.warning("WhatsApp is switched on but has no token or phone id - "
                            "`jarvis setkey whatsapp` and set whatsapp.phone_id")
            else:
                talk.hook("/wa", on_get=channel.challenge, on_post=channel.deliver)
                log.info("WhatsApp Cloud channel ready on /wa")
        threading.Thread(target=keeper.watch_services, name="jarvis-phone",
                         args=(self.settings,), kwargs={"log": note}, daemon=True).start()


    # ---- the screen -------------------------------------------------------------------------
    def desk_open(self, fullscreen: bool | None = None) -> bool:
        """Put the interface on the screen. A child of this process inherits the window session.

        Started through our own little app bundle rather than bare `python3`, so the Dock says
        JARVIS and shows the reactor instead of a python rocket."""
        import subprocess

        from ui import appbundle

        if fullscreen is None:
            fullscreen = bool(self.settings.get("desk.fullscreen", False))
        python = appbundle.ensure() or sys.executable
        argv = [str(python), str(ROOT / "jarvis.py"), "desk", "--viewer"]
        if fullscreen:
            argv.append("--fullscreen")
        try:
            self.viewer = subprocess.Popen(argv, cwd=str(ROOT), stdin=subprocess.DEVNULL,
                                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.watch_over(self.viewer.pid)
            return True
        except Exception:
            log.exception("couldn't open the interface")
            return False

    @staticmethod
    def viewer_pid() -> int | None:
        """A window that is already open - including one this process did not start.

        After the engine restarts, the window it left behind is still on the screen and still
        talking to 127.0.0.1; opening a second one would give you two of everything."""
        import subprocess

        try:
            found = subprocess.run(["pgrep", "-f", "jarvis[.]py desk --viewer"],
                                   capture_output=True, text=True, timeout=5)
        except Exception:
            return None
        mine = os.getpid()
        for line in found.stdout.split():
            if line.isdigit() and int(line) != mine:
                return int(line)
        return None

    def fresh_window(self) -> None:
        """Open the interface at startup, replacing any window the last engine left behind.

        A window outlives the engine that served it and cannot survive it: the page holds a secret
        generated when that engine started, so once it is gone the window sits there saying ENGINE
        AWAY until somebody closes it. Raising that is worse than useless. Any window open before
        this engine has started one of its own belongs to the last engine, so it goes - which is
        why this is not `summon`, where raising the window you already have is exactly right."""
        import signal

        stale = self.viewer_pid()
        if stale:
            try:
                os.kill(stale, signal.SIGTERM)
                log.info("closed the window the last engine left behind (pid %s)", stale)
            except OSError:
                pass
        self.desk_open()

    @staticmethod
    def front(pid: int) -> bool:
        """Raise a window that is already open. False if macOS wouldn't do it."""
        import subprocess

        try:
            done = subprocess.run(["osascript", "-e",
                                   'tell application "System Events" to set frontmost of '
                                   '(first process whose unix id is %d) to true' % pid],
                                  capture_output=True, timeout=10)
        except Exception:
            return False
        return done.returncode == 0

    @staticmethod
    def watch_over(pid: int) -> None:
        """Tell the interface whose window it is in, so the live picture is taken from under it."""
        try:
            from core import webui
            webui.watching(pid)
        except Exception:
            pass

    def summon(self) -> None:
        """Ctrl+Shift+J. Bring the interface up - or back, if it was closed.

        When it is already open this only raises the window: the page is not reloaded, so nothing in
        it knows it has just been summoned and no amount of animation in the page would ever play.
        Hence the push - it is the only way the page finds out that the hotkey was pressed.
        """
        alive = self.viewer is not None and self.viewer.poll() is None
        pid = self.viewer.pid if alive else self.viewer_pid()
        if pid and self.front(pid):
            self.watch_over(pid)
            _push("summoned")
            return
        self.desk_open()

    def interrupt(self) -> None:
        """Ctrl+Shift+C. Stop whatever is being worked on."""
        if self.jarvis is not None:
            try:
                self.jarvis.interrupt()
            except Exception:
                log.exception("interrupt failed")
        from core import webui
        webui.push("event", text="Stopped.")

    def forget(self) -> None:
        """Ctrl+Shift+R. A clean slate: the screen and the short conversation memory both."""
        if self.jarvis is not None:
            try:
                self.jarvis.history.clear()
            except Exception:
                pass
        from core import webui
        webui.forget()

    def remember(self, listener) -> None:
        """Hold on to the listener for this shortcut, in place of any earlier attempt at it."""
        self.listeners = [old for old in self.listeners if old.spec != listener.spec]
        self.listeners.append(listener)

    def keep_trying(self, failed: list, gap: float) -> None:
        """Ask macOS again every so often, until it says yes or JARVIS is asked to stop."""
        while failed and not STOP.wait(gap):
            failed = self.hotkeys(failed, retry=0.0)
        if not failed:
            log.info("the shortcuts are working now - macOS let us hear the keyboard")

    def hotkeys(self, wanted: list | None = None, retry: float = 30.0) -> list:
        """Start the global shortcuts, and give back the ones macOS would not allow.

        A refusal is not final. Input Monitoring can be switched on at any moment - after a rebuilt
        app bundle it has to be - and when it is, the shortcuts should simply start working. Being
        told to restart JARVIS to pick up a permission is the sort of thing that gets left undone."""
        from window_manager.hotkey import HotkeyListener

        def announced(what, spec, action):
            """Say in the log that the key was heard, so a shortcut that registers but never
            arrives can be told apart from one that arrives and then fails."""
            def fired():
                log.info("%s shortcut pressed", what)
                self.heard[spec] = self.heard.get(spec, 0) + 1
                try:
                    action()
                except Exception:
                    log.exception("%s shortcut failed", what)
            return fired

        if wanted is None:
            wanted = [(str(self.settings.get("window.hotkey", "ctrl+shift+j")), self.summon,
                       0x4A41, "summon"),
                      (str(self.settings.get("window.interrupt_hotkey", "ctrl+shift+c")),
                       self.interrupt, 0x4A42, "interrupt"),
                      (str(self.settings.get("window.reset_hotkey", "ctrl+shift+r")),
                       self.forget, 0x4A43, "reset")]
        failed = []
        for spec, action, ident, what in wanted:
            try:
                listener = HotkeyListener(spec, announced(what, spec, action), hotkey_id=ident,
                                          name=f"jarvis-{what}")
                listener.role = what
                listener.start()
                listener.ready.wait(3)
                if listener.error:
                    log.warning("%s shortcut (%s): %s", what, spec, listener.error)
                    failed.append((spec, action, ident, what))
                else:
                    log.info("%s on %s", what, spec)
                self.remember(listener)
            except Exception as exc:
                log.warning("%s shortcut unavailable: %s", what, exc)
                failed.append((spec, action, ident, what))
        if failed and retry:
            threading.Thread(target=self.keep_trying, args=(failed, retry),
                             name="jarvis-shortcuts", daemon=True).start()
        return failed

    @staticmethod
    def may_press() -> bool | None:
        """May this process press keys? None if there is no way to tell (not a Mac)."""
        try:
            import HIServices

            return bool(HIServices.AXIsProcessTrusted())
        except Exception:
            return None

    def shortcut_check(self, wait: float = 2.0) -> dict:
        """Are the global shortcuts really arriving? Press each one and see whether it comes back.

        Registering a shortcut is not the same as receiving it: macOS hands out an event tap that
        can sit there hearing nothing at all, with no error anywhere - which is exactly how these
        failed before. The only honest test is to press the keys, so that is what this does. They
        are real keystrokes, so whatever window is in front sees them too."""
        from core import oslayer
        from window_manager.hotkey import HotkeyListener

        # Two permissions, not one. Listening for a shortcut is Input Monitoring; pressing one to
        # find out whether it works is Accessibility. Without the second we can still say what is
        # listening - we just cannot prove it, and must not report a working shortcut as broken.
        blind = self.may_press() is False
        # A tap keeps working after the permission behind it is taken away - until the next restart,
        # when it silently doesn't. Worth saying out loud while there is still something to see.
        withdrawn = HotkeyListener.input_monitoring() not in (0, None)
        found = {}
        for listener in self.listeners:
            spec, role = listener.spec, getattr(listener, "role", listener.spec)
            state = "heard"
            if listener.error:
                state = f"not listening: {listener.error}"
            elif blind:
                state = "listening, but I can't press keys to check it"
            else:
                mods, main = HotkeyListener.parse_spec(spec)
                before = self.heard.get(spec, 0)
                if not main:
                    state = "unreadable"
                else:
                    # Twice, with a breath in between: a synthetic keystroke sent in the same
                    # instant as the one before it does get dropped now and then, and one dropped
                    # press is not a broken shortcut. A shortcut nothing is listening for has an
                    # error on its listener and never reaches here.
                    for attempt in range(2):
                        time.sleep(0.4)
                        if not oslayer.key_press(main, sorted(mods)):
                            state = "couldn't press it to find out"
                            break
                        deadline = time.time() + wait
                        while time.time() < deadline and self.heard.get(spec, 0) == before:
                            time.sleep(0.05)
                        if self.heard.get(spec, 0) > before:
                            break
                        state = "pressed, never arrived"
            found[role] = {"keys": spec, "state": state}
        answer = {"ok": all(f["state"] == "heard" for f in found.values()), "shortcuts": found}
        if withdrawn and not any("not listening" in f["state"] for f in found.values()):
            answer["ok"] = False
            answer["note"] = ("These are listening on a permission that has since been taken away, "
                              "and will stop the next time JARVIS restarts. Put JARVIS back into "
                              "System Settings > Privacy & Security > Input Monitoring.")
            return answer
        if blind:
            answer["note"] = ("Add JARVIS to System Settings > Privacy & Security > Accessibility "
                              "as well - it is what lets me press a key, raise my own window and "
                              "move the mouse. Input Monitoring only covers listening.")
        return answer

    def voice(self) -> None:
        """Say "Jarvis, ..." out loud, as before - the ear is the engine's, not the window's."""
        try:
            from core import voice

            voice.configure(on_command=lambda text: self.ask(text),
                            on_state=lambda state, detail=None: _push("voice", state=state),
                            settings=self.settings)
            if self.settings.get("voice.enabled", False):
                log.info("voice: %s", voice.start())
        except Exception as exc:
            log.warning("voice unavailable: %s", exc)

    def reminders(self) -> None:
        try:
            from core import oslayer, reminders

            reminders.start_loop(emit=lambda text: _push("event", text=f"\u23f0 {text}"),
                                 speak=self.say,
                                 notify=lambda text: oslayer.notify(text, "JARVIS"))
        except Exception as exc:
            log.warning("reminders unavailable: %s", exc)
        try:
            from core import sentinel

            sentinel.start(self.settings, emit=lambda text: _push("event", text=f"\u26a0 {text}"),
                           speak=self.say)
        except Exception as exc:
            log.warning("alerts unavailable: %s", exc)
        try:
            from core import watch

            watch.start(self.settings, emit=lambda text: _push("event", text=f"\U0001f440 {text}"),
                        speak=self.say)
        except Exception as exc:
            log.warning("watching unavailable: %s", exc)

    def initiative(self) -> None:
        """The two loops that make JARVIS something with a life of its own rather than a prompt with hands.

        The agenda is its to-do list - scheduled tasks and the six-hourly self-review. The evolution pass
        notices what is failing and either fixes it or asks. The heartbeat reads the journal back and keeps
        what it knows about him current. All three start whether or not a screen is open: remembering him
        shouldn't depend on a window being up.
        """
        try:
            from core import agenda

            agenda.start(self.jarvis, emit=lambda text: _push("event", text=f"\U0001f4cb {text}"))
        except Exception as exc:
            log.warning("agenda unavailable: %s", exc)
        try:
            from core import waking

            waking.started()      # a fresh JARVIS owes the long greeting
            waking.start()
        except Exception as exc:
            log.warning("waking mark unavailable: %s", exc)
        try:
            from core.evolution import maintenance

            maintenance.start(self.jarvis, emit=lambda text: (log.info("evolution: %s", text),
                                                              _push("event", text=f"\U0001f9ec {text}")))
        except Exception as exc:
            log.warning("evolution loop unavailable: %s", exc)
        try:
            from core import heartbeat

            heartbeat.start(self.settings, lambda: getattr(self.jarvis, "llm", None),
                            emit=lambda text: (log.info("heartbeat: %s", text),
                                               _push("event", text=f"\U0001f9e0 {text}")))
        except Exception as exc:
            log.warning("heartbeat unavailable: %s", exc)

    def say(self, text: str) -> None:
        try:
            from core import voice
            speaker = voice.speaker()
            if speaker is not None:
                speaker.say(text)
        except Exception:
            pass


def _push(kind: str, **fields) -> None:
    try:
        from core import webui
        webui.push(kind, **fields)
    except Exception:
        pass


def run(settings=None, desktop: bool = False) -> int:
    """Start a headless JARVIS and stay up until something asks it to stop."""
    from core.config import load_settings, user_dir
    from window_manager.ipc import ControlServer

    settings = settings or load_settings()
    logging.basicConfig(filename=str(user_dir() / ("daemon.log" if desktop else "serve.log")),
                        level=logging.INFO,
                        format="%(asctime)s %(name)s %(levelname)s %(message)s")
    engine = Headless(settings)
    control = ControlServer(engine.on_command, int(settings.get("window.ipc_port", 47821)))
    control.start()
    log.info("JARVIS serving headless (pid %s, control port %s)", os.getpid(), control.port)
    print(("JARVIS is up (pid %d, control port %d)." % (os.getpid(), control.port)) if desktop else
          ("JARVIS is serving with no screen (pid %d, control port %d)." % (os.getpid(), control.port)),
          flush=True)
    try:
        engine.boot()
    except Exception:
        log.exception("engine failed to start")
        print("JARVIS failed to start - see the log.", flush=True)
        return 1
    engine.channels()
    engine.initiative()        # its agenda and its memory, screen or no screen
    if desktop:
        engine.voice()
        engine.reminders()
        engine.hotkeys()
        if settings.get("desk.open_at_start", True):
            engine.fresh_window()       # never the window the last engine left behind
            log.info("interface opened on the screen")
    try:
        while not STOP.wait(1.0):
            pass
    except KeyboardInterrupt:
        pass
    log.info("JARVIS serving stopped")
    try:
        control.close()
    except Exception:
        pass
    return 0
