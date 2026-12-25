"""The new face of JARVIS: a full-screen interface, served locally, drawn in the Mac's own WebKit.

The old panel is a Tk window with a rendered arc reactor. This is the same engine behind glass: the
page lives in ui/web/, this module serves it to 127.0.0.1 and streams what JARVIS is doing as it
happens, so a task running in the background can be watched rather than waited for.

Nothing here is reachable from outside this Mac - the server binds to the loopback address and every
request carries a secret made at startup.
"""
from __future__ import annotations

import json
import queue
import secrets
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "ui" / "web"
PORT = 8766
KEEP_TASKS = 25          # finished tasks kept, so you can look back at what it did
# Stages whose work is yours rather than JARVIS's: nothing here goes live, and nothing here puts
# this window in front of what you are doing.
QUIET_STAGES = {"gesture"}
KEEP_STEPS = 60
TAIL = 4.0               # how long the picture runs on after a task says it has finished          # steps kept per task: enough to show the work, not a transcript


class Feed:
    """Everything JARVIS says, fanned out to whoever is watching."""

    def __init__(self):
        self.watchers: list[queue.Queue] = []
        self._lock = threading.Lock()

    def join(self) -> queue.Queue:
        channel: queue.Queue = queue.Queue(maxsize=200)
        with self._lock:
            self.watchers.append(channel)
        return channel

    def leave(self, channel: queue.Queue) -> None:
        with self._lock:
            if channel in self.watchers:
                self.watchers.remove(channel)

    def anyone(self) -> bool:
        """Is a window actually open and reading? Nothing worth doing for an empty room."""
        with self._lock:
            return bool(self.watchers)

    def push(self, kind: str, **fields) -> None:
        line = json.dumps({"kind": kind, "at": time.time(), **fields})
        with self._lock:
            watching = list(self.watchers)
        for channel in watching:
            try:
                channel.put_nowait(line)
            except queue.Full:
                pass          # a page that has stopped reading is not worth blocking the engine for


class Desk:
    """The state the interface draws: what's running, what was said, what JARVIS knows."""

    def __init__(self, ask, settings=None, speak=None):
        self.ask = ask
        self.settings = settings
        self.speak = speak
        self.feed = Feed()
        from core import livestream

        self.viewer_pid = 0             # the window to look beneath, so it isn't in its own picture
        self._beneath = None
        self._beneath_at = 0.0
        self.live = livestream.Stream(
            below=self.under,
            on_change=lambda on, why="": self.feed.push("watch", on=on, why=why))
        self.tasks: list[dict] = []
        self.waiting: dict[str, dict] = {}     # approvals the screen has not answered yet
        self.started = time.time()
        self._lock = threading.Lock()

    @staticmethod
    def allowed_to_watch():
        """Whether macOS will show us other apps' windows. Without it the picture is real but
        nearly empty - the desktop and the menu bar and nothing that is actually happening - which
        is worse than saying so plainly."""
        from core import livestream

        return livestream.allowed()

    def show(self) -> None:
        """Start the live picture - but only if there is a window open to show it in.

        Taking a picture of the screen that nobody is looking at is waste at best and worse than
        waste at worst, so an empty room means no camera."""
        if self.feed.anyone():
            self.live.touch()

    def under(self):
        """Which window to look beneath. Looked up now and then rather than every frame - it only
        changes when the window is closed and opened again."""
        from core import livestream

        if not self.viewer_pid:
            return None
        now = time.monotonic()
        if self._beneath is None or now - self._beneath_at > 5.0:
            self._beneath = livestream.window_of(self.viewer_pid)
            self._beneath_at = now
        return self._beneath

    # ---- work ------------------------------------------------------------------------------------
    def submit(self, text: str, spoken: bool = False) -> dict:
        """Take a request and start it. Returns the task at once - the answer arrives on the feed."""
        request = str(text or "").strip()
        if not request:
            return {"error": "nothing to do"}
        task = {"id": uuid.uuid4().hex[:8], "text": request, "state": "running", "quiet": False,
                "steps": [], "answer": "", "started": time.time(), "finished": 0.0}
        with self._lock:
            self.tasks.insert(0, task)
            del self.tasks[KEEP_TASKS:]
        self.feed.push("task", task=self.brief(task))
        self.show()                     # the picture starts with the work, and only with the work
        threading.Thread(target=self._work, args=(task, spoken), name="jarvis-desk-task",
                         daemon=True).start()
        return self.brief(task)

    def keep_showing(self, task: dict, done: threading.Event) -> None:
        """A long stretch with nothing to report is still work. Without this the picture times out
        in the middle of a task and the window drops back behind whatever it is driving - which is
        the one moment you wanted to be watching."""
        while not done.wait(2.0):
            if task.get("quiet") or task["state"] != "running":
                return
            self.show()

    def _work(self, task: dict, spoken: bool) -> None:
        done = threading.Event()
        threading.Thread(target=self.keep_showing, args=(task, done), name="jarvis-keep-showing",
                         daemon=True).start()
        try:
            answer = str(self.ask(task["text"]) or "").strip() or "Done, sir."
            task["state"] = "done"
        except Exception as exc:
            answer = f"That went wrong, sir: {exc}"
            task["state"] = "failed"
        task["answer"] = answer
        task["finished"] = time.time()
        done.set()
        with self._lock:
            still = any(t["state"] == "running" for t in self.tasks)
        if not still:
            # Not stop() but settle(): whatever the task set in motion is usually still arriving on
            # the screen. The loop ends by itself a few seconds later and the last frame goes with it.
            self.live.settle(TAIL)
        self.feed.push("task", task=self.brief(task))
        self.feed.push("answer", id=task["id"], text=answer)
        if spoken and self.speak:
            try:
                self.speak(answer)
            except Exception:
                pass

    def ask_permission(self, req, wait: float = 180.0) -> str:
        """Put an approval in front of whoever is at the screen and wait for the answer.

        The old panel had buttons; this is where they went. Nobody there, or nobody deciding,
        means no - an unattended machine should not quietly do risky things."""
        ident = uuid.uuid4().hex[:8]
        answered = threading.Event()
        pending = {"decision": "deny", "event": answered}
        with self._lock:
            self.waiting[ident] = pending
        self.feed.push("confirm", id=ident,
                       summary=str(getattr(req, "summary", req) or "")[:300],
                       details=str(getattr(req, "details", "") or "")[:600],
                       capability=str(getattr(req, "capability", "") or ""))
        answered.wait(timeout=wait)
        with self._lock:
            self.waiting.pop(ident, None)
        self.feed.push("confirmed", id=ident, decision=pending["decision"])
        return pending["decision"]

    def decide(self, ident: str, decision: str) -> bool:
        """The answer coming back from the interface."""
        choice = decision if decision in ("once", "always", "deny") else "deny"
        with self._lock:
            pending = self.waiting.get(ident)
        if pending is None:
            return False
        pending["decision"] = choice
        pending["event"].set()
        return True

    def forget(self) -> None:
        """Ctrl+Shift+R: wipe the screen and the short conversation memory both."""
        with self._lock:
            self.tasks.clear()
        self.live.stop()
        self.feed.push("reset")

    def step(self, stage: str, message: str) -> None:
        """A line of working-out from the engine. It belongs to whatever is running now."""
        text = str(message or "").strip()
        if not text:
            return
        with self._lock:
            running = next((t for t in self.tasks if t["state"] == "running"), None)
            if running is not None:
                running["steps"].append({"stage": stage, "text": text, "at": time.time()})
                del running["steps"][:-KEEP_STEPS]
                ident = running["id"]
            else:
                ident = ""
            hush = stage in QUIET_STAGES
            turned = hush and running is not None and not running.get("quiet")
            if turned:
                running["quiet"] = True
        if hush:
            # Hand control is not background work: you are driving, in real time, and the last
            # thing you need is this window in front of the screen you are pointing at. The card
            # goes quiet and stays quiet for as long as it is running.
            self.live.stop()
            if turned:
                self.feed.push("task", task=self.brief(running))
        else:
            # Work asked for from the phone or by voice has no task on this screen, and is exactly
            # what you cannot otherwise see happening. A step is a sign of life either way.
            self.show()
        self.feed.push("step", id=ident, stage=stage, text=text)

    def brief(self, task: dict) -> dict:
        return {"id": task["id"], "text": task["text"], "state": task["state"],
                "answer": task["answer"], "steps": task["steps"][-KEEP_STEPS:],
                "quiet": bool(task.get("quiet")),
                "started": task["started"], "finished": task["finished"]}

    # ---- what the panels show --------------------------------------------------------------------
    def state(self) -> dict:
        import platform

        with self._lock:
            tasks = [self.brief(t) for t in self.tasks]
        return {"systems": self.systems(), "awareness": self.awareness(platform),
                "memory": self.memory(), "tasks": tasks,
                "live": {"on": self.live.running(), "trouble": self.live.trouble,
                         "allowed": self.allowed_to_watch()},
                "up_for": int(time.time() - self.started)}

    def systems(self) -> list[dict]:
        """The four lights: is the brain there, the voice, the memory, the ear."""
        out = []
        try:
            from core.llm_router import LLMRouter
            from core.config import load_settings
            settings = self.settings or load_settings()
            router = LLMRouter(settings)
            provider = getattr(router, "provider", None) or settings.get("llm.provider", "auto")
            out.append({"name": "AI", "state": "Ready", "ok": True, "detail": str(provider)})
        except Exception as exc:
            out.append({"name": "AI", "state": "Unavailable", "ok": False, "detail": str(exc)[:60]})
        try:
            from core import voice
            live = bool(voice.listening())
            out.append({"name": "Voice", "state": "Connected" if live else "Idle", "ok": live,
                        "detail": "listening for 'Jarvis'" if live else "say /voice on"})
        except Exception:
            out.append({"name": "Voice", "state": "Idle", "ok": False, "detail": ""})
        try:
            from core.config import memory_dir
            where = memory_dir()
            kept = len(list(where.glob("*.json"))) if where.exists() else 0
            out.append({"name": "Memory", "state": "Active", "ok": True,
                        "detail": f"{kept} file(s) of recall"})
        except Exception:
            out.append({"name": "Memory", "state": "Off", "ok": False, "detail": ""})
        try:
            from core import cloudlink
            linked = bool(cloudlink.address())
            out.append({"name": "Cloud", "state": "Linked" if linked else "Local only",
                        "ok": linked, "detail": cloudlink.address() or "no cloud address"})
        except Exception:
            out.append({"name": "Cloud", "state": "Local only", "ok": False, "detail": ""})
        try:
            # The loop that changes JARVIS deserves a light of its own: until now the only way to
            # know whether it was allowed to act today was to ask it in a terminal.
            from core.evolution import trust

            if trust.stopped():
                out.append({"name": "Evolution", "state": "Stopped", "ok": False,
                            "detail": "jarvis evolution resume"})
            else:
                how = trust.mode()
                can = [r["kind"] for r in trust.summary() if r["trusted"]]
                out.append({"name": "Evolution", "state": how.title(), "ok": how != "off",
                            "detail": ("may act on its own: " + ", ".join(can)) if can
                                      else "proposing only - nothing trusted yet"})
        except Exception:
            out.append({"name": "Evolution", "state": "Off", "ok": False, "detail": ""})
        return out

    def awareness(self, platform) -> list[dict]:
        import datetime as dt

        where = f"Desktop session - {platform.system().replace('Darwin', 'macOS')}"
        try:
            from core import talk
            phone = talk.public_url() or (talk.url() if talk.running() else "")
        except Exception:
            phone = ""
        return [
            {"label": "Environment", "value": where},
            {"label": "Phone", "value": "Reachable from anywhere" if phone else "Not published"},
            {"label": "Time", "value": dt.datetime.now().strftime("%H:%M")},
        ]

    def memory(self) -> list[dict]:
        """A glance at what JARVIS is carrying: the work in hand, and how you like it done."""
        out = []
        try:
            from core.config import memory_dir
            from memory.store import MemoryStore

            store = MemoryStore(memory_dir(), 5000)
            kept = store.interactions()
            out.append({"label": "Conversations", "value": f"{len(kept)} remembered"})
            for item in reversed(kept[-2:]):
                said = str(item.get("request") or "")
                if said:
                    out.append({"label": "Lately", "value": said[:70]})
        except Exception:
            pass
        try:
            from core.agenda import AgendaStore
            items = AgendaStore().list()      # was .all(), which has never existed: this read 0 forever
            out.append({"label": "Agenda", "value": f"{len(items)} standing task(s)"})
        except Exception:
            pass
        try:
            from core import soul

            report = soul.status()
            its_own = [f["file"] for f in report["files"] if not f["untouched"]]
            out.append({"label": "Itself", "value": (", ".join(its_own) + " rewritten") if its_own
                        else "as it shipped"})
        except Exception:
            pass
        if not out:
            out.append({"label": "Memory", "value": "nothing recalled yet"})
        return out


from core import skillpages, skillstore    # a skill's own page, and the store behind it

_ACTIVE: "Server | None" = None
_HANDLERS: dict = {}


class Server:
    def __init__(self, desk: Desk, port: int = PORT, secret: str | None = None):
        self.desk = desk
        self.port = int(port)
        self.secret = secret or secrets.token_urlsafe(16)
        self.httpd = None
        self._thread = None

    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/?k={self.secret}"

    def running(self) -> bool:
        return self.httpd is not None and self._thread is not None and self._thread.is_alive()

    def start(self) -> str:
        desk, secret = self.desk, self.secret

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_args):
                pass

            def _allowed(self) -> bool:
                asked = parse_qs(urlparse(self.path).query).get("k", [""])[0]
                return asked == secret or self.headers.get("X-Jarvis") == secret

            def _send(self, code: int, body, kind="text/plain; charset=utf-8"):
                if isinstance(body, str):
                    body = body.encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)

            def _skill_route(self):
                """("name", wants_data) for a /skill/... path, else None. Checked BEFORE the desk secret:
                a skill page is never given that secret, because with it a forged page could drive
                JARVIS through /ask. It carries a token good for its own store and nothing else."""
                route = urlparse(self.path).path.rstrip("/")
                if not route.startswith("/skill/"):
                    return None
                rest = route[len("/skill/"):]
                name, _, tail = rest.partition("/")
                if tail not in ("", "data"):
                    return None
                offered = parse_qs(urlparse(self.path).query).get("t", [""])[0]
                if not skillpages.allowed(secret, name, offered):
                    return ("", False)          # a real /skill path, but not with that token
                return (name, tail == "data")

            def do_GET(self):
                route = urlparse(self.path).path
                mine = self._skill_route()
                if mine is not None:
                    name, wants_data = mine
                    if not name:
                        return self._send(403, "Not for this page.")
                    if wants_data:
                        return self._send(200, json.dumps(skillstore.for_skill(name).all()),
                                          "application/json")
                    html = skillpages.read(name)
                    return self._send(200, html, "text/html; charset=utf-8") if html \
                        else self._send(404, "that skill has no page")
                if not self._allowed():
                    return self._send(403, "Not for this device.")
                if route in ("/", "/index.html"):
                    return self._send(200, page(secret), "text/html; charset=utf-8")
                if route == "/mini":
                    # The little always-on-top reactor that stands in for the panel while it is away.
                    body = (WEB / "mini.html").read_text()
                    return self._send(200, body, "text/html; charset=utf-8")
                if route in ("/app.js", "/app.css"):
                    kind = "application/javascript" if route.endswith(".js") else "text/css"
                    return self._send(200, (WEB / route.lstrip("/")).read_text(), kind)
                if route == "/greeting":
                    # Asked once per page load, and answering it CONSUMES the long greeting - which is
                    # why it is its own route and not a field on /state, which is polled every four
                    # seconds and would eat it before the page had drawn a single frame.
                    from core import waking

                    return self._send(200, json.dumps({"greeting": waking.greeting()}),
                                      "application/json")
                if route == "/state":
                    return self._send(200, json.dumps(desk.state()), "application/json")
                if route == "/events":
                    return self._stream()
                if route == "/live":
                    return self._watch()
                return self._send(404, "no such page")

            def _watch(self):
                """The live picture, as motion JPEG - an <img> can show it with no help from us.

                Frames are handed straight from memory to this socket and never written down. When
                the work stops the loop stops, the response ends, and the picture in the card goes
                with it."""
                self.send_response(200)
                self.send_header("Content-Type",
                                 "multipart/x-mixed-replace; boundary=jarvisframe")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Connection", "close")
                self.end_headers()
                self.close_connection = True
                sent = 0.0
                quiet = time.time()
                try:
                    while desk.live.running():
                        frame, stamp = desk.live.frame()
                        if frame and stamp > sent:
                            sent, quiet = stamp, time.time()
                            self.wfile.write(b"--jarvisframe\r\nContent-Type: image/jpeg\r\n"
                                             b"Content-Length: " + str(len(frame)).encode()
                                             + b"\r\n\r\n" + frame + b"\r\n")
                            self.wfile.flush()
                        elif time.time() - quiet > 20:
                            break               # nothing to show and nothing coming
                        time.sleep(0.08)
                    self.wfile.write(b"--jarvisframe--\r\n")
                    self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass

            def _stream(self):
                """Server-sent events: the page watches JARVIS work, line by line."""
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Connection", "keep-alive")
                self.end_headers()
                channel = desk.feed.join()
                try:
                    self.wfile.write(b": hello\n\n")
                    self.wfile.flush()
                    while True:
                        try:
                            line = channel.get(timeout=15)
                        except queue.Empty:
                            self.wfile.write(b": still here\n\n")   # keep the pipe warm
                            self.wfile.flush()
                            continue
                        self.wfile.write(f"data: {line}\n\n".encode("utf-8"))
                        self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass
                finally:
                    desk.feed.leave(channel)

            def do_POST(self):
                mine = self._skill_route()
                route = urlparse(self.path).path
                length = min(int(self.headers.get("Content-Length") or 0), 64 * 1024)
                raw = self.rfile.read(length).decode("utf-8", "replace") if length else "{}"
                try:
                    sent = json.loads(raw or "{}")
                except ValueError:
                    return self._send(400, "that isn't JSON")
                if mine is not None:
                    name, wants_data = mine
                    if not name or not wants_data:
                        return self._send(403, "Not for this page.")
                    store = skillstore.for_skill(name)
                    if sent.get("__clear"):
                        store.clear()
                        return self._send(200, json.dumps({}), "application/json")
                    if not isinstance(sent, dict):
                        return self._send(400, "that isn't an object")
                    try:
                        kept = store.update(**{str(k): v for k, v in sent.items()})
                    except (ValueError, skillstore.StoreFull) as exc:
                        return self._send(400, str(exc))
                    return self._send(200, json.dumps(kept), "application/json")
                if not self._allowed():
                    return self._send(403, "Not for this device.")
                if route == "/ask":
                    out = desk.submit(str(sent.get("text") or ""), bool(sent.get("spoken")))
                    return self._send(200, json.dumps(out), "application/json")
                if route == "/decide":
                    ok = desk.decide(str(sent.get("id") or ""), str(sent.get("decision") or "deny"))
                    return self._send(200, json.dumps({"ok": ok}), "application/json")
                return self._send(404, "no such page")

        self.httpd = ThreadingHTTPServer(("127.0.0.1", self.port), Handler)
        self.port = int(self.httpd.server_address[1])
        self._thread = threading.Thread(target=self.httpd.serve_forever, daemon=True,
                                        name="jarvis-desk")
        self._thread.start()
        return self.url()

    def stop(self) -> None:
        if self.httpd is not None:
            self.httpd.shutdown()
            self.httpd.server_close()
            self.httpd = None


def page(secret: str) -> str:
    """The interface, with its own secret baked in so it can talk back."""
    html = (WEB / "index.html").read_text()
    return html.replace("__SECRET__", secret)


# ---- what the rest of JARVIS calls ----------------------------------------------------------------

def configure(ask, settings=None, speak=None) -> None:
    _HANDLERS.update(ask=ask, settings=settings, speak=speak)


def start(port: int = PORT) -> str:
    """Serve the interface. Returns the address to point a window at."""
    global _ACTIVE
    if _ACTIVE is not None and _ACTIVE.running():
        return _ACTIVE.url()
    if not _HANDLERS.get("ask"):
        return ""
    desk = Desk(_HANDLERS["ask"], settings=_HANDLERS.get("settings"), speak=_HANDLERS.get("speak"))
    _ACTIVE = Server(desk, port=port)
    return _ACTIVE.start()


def stop() -> None:
    global _ACTIVE
    if _ACTIVE is not None:
        _ACTIVE.stop()
        _ACTIVE = None


def running() -> bool:
    return _ACTIVE is not None and _ACTIVE.running()


def url() -> str:
    return _ACTIVE.url() if running() else ""


def page_url(name: str) -> str:
    """Where one skill's own page is being served, or "" if there is no page or no server.

    The token in it is derived from the desk secret and is good for that skill's store alone - see
    core/skillpages.py for why it isn't the secret itself.
    """
    if not running() or not skillpages.exists(name):
        return ""
    try:
        return skillpages.url(name, _ACTIVE.port, _ACTIVE.secret)
    except ValueError:
        return ""


def desk() -> Desk | None:
    return _ACTIVE.desk if running() else None


def push(kind: str, **fields) -> None:
    """Send something to the interface - an event, a reply, a change of voice state."""
    if running():
        _ACTIVE.desk.feed.push(kind, **fields)


def confirm(req) -> str:
    """The engine asking permission. Routed to the interface; refused if there is no interface."""
    if running():
        return _ACTIVE.desk.ask_permission(req)
    return "deny"


def forget() -> None:
    if running():
        _ACTIVE.desk.forget()


def step(stage: str, message: str) -> None:
    """A line of the engine's working-out, shown under whatever task is running."""
    if running():
        _ACTIVE.desk.step(stage, message)


def watching(pid: int) -> None:
    """Whose window the interface is in, so the live picture is taken from beneath it rather than
    showing this window inside itself, forever."""
    if running():
        _ACTIVE.desk.viewer_pid = int(pid or 0)
        _ACTIVE.desk._beneath = None
