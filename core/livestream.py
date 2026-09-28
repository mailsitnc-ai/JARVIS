"""A live look at what JARVIS is doing, while it is doing it - and nothing kept afterwards.

The rules this is built to, in order:

  * No frame is ever written to disk. Capture, scale and encode all happen in memory, and the only
    thing held anywhere is the single newest frame, overwritten several times a second.
  * No frame is ever shown to a model. This is a window for you, not an input to the assistant -
    nothing here touches the vision path, the LLM, or the cloud.
  * Nothing is captured unless JARVIS is actually working. The camera-shutter rule: when the task
    ends the loop stops and the last frame is dropped on the way out.
  * It is served to 127.0.0.1 only, behind the same per-start secret as the rest of the interface.

The picture is taken from below JARVIS's own window where that is possible, so you see the thing
being driven rather than an infinite tunnel of this window inside itself.
"""
from __future__ import annotations

import logging
import threading
import time

log = logging.getLogger("jarvis.live")

FPS = 6.0                # enough to follow a pointer; far less than enough to be expensive
WIDTH = 760              # the card is small - full resolution would be thrown away anyway
QUALITY = 0.45
IDLE = 5.0               # seconds after the last sign of work before the picture stops


def allowed() -> bool | None:
    """May we see the screen? None if the question doesn't apply (not a Mac, no Quartz)."""
    try:
        import Quartz

        return bool(Quartz.CGPreflightScreenCaptureAccess())
    except Exception:
        return None


def window_of(pid: int) -> int | None:
    """The number of the given process's real window, so we can ask for everything beneath it."""
    try:
        import Quartz

        listing = Quartz.CGWindowListCopyWindowInfo(
            Quartz.kCGWindowListOptionOnScreenOnly, Quartz.kCGNullWindowID) or []
        for entry in listing:
            if int(entry.get("kCGWindowOwnerPID", -1)) != pid:
                continue
            if int(entry.get("kCGWindowLayer", 0)) != 0:
                continue
            return int(entry.get("kCGWindowNumber", 0)) or None
    except Exception:
        pass
    return None


def _shrink(image, width: int):
    """Scale a CGImage down, in memory, with no file anywhere in the story."""
    import Quartz

    had = Quartz.CGImageGetWidth(image)
    if had <= width:
        return image
    tall = max(1, int(Quartz.CGImageGetHeight(image) * width / had))
    space = Quartz.CGColorSpaceCreateDeviceRGB()
    context = Quartz.CGBitmapContextCreate(None, width, tall, 8, 0, space,
                                           Quartz.kCGImageAlphaNoneSkipFirst)
    if context is None:
        return image
    Quartz.CGContextSetInterpolationQuality(context, Quartz.kCGInterpolationMedium)
    Quartz.CGContextDrawImage(context, Quartz.CGRectMake(0, 0, width, tall), image)
    return Quartz.CGBitmapContextCreateImage(context)


def _jpeg(image) -> bytes | None:
    import CoreFoundation
    import Quartz

    data = CoreFoundation.CFDataCreateMutable(None, 0)
    dest = Quartz.CGImageDestinationCreateWithData(data, "public.jpeg", 1, None)
    if dest is None:
        return None
    Quartz.CGImageDestinationAddImage(
        dest, image, {Quartz.kCGImageDestinationLossyCompressionQuality: QUALITY})
    if not Quartz.CGImageDestinationFinalize(dest):
        return None
    return bytes(data)


def grab(below: int | None = None) -> bytes | None:
    """One frame, as JPEG bytes. Nothing is stored; the caller gets the only copy."""
    try:
        import Quartz

        if below:
            image = Quartz.CGWindowListCreateImage(
                Quartz.CGRectInfinite, Quartz.kCGWindowListOptionOnScreenBelowWindow, below,
                Quartz.kCGWindowImageNominalResolution)
        else:
            image = Quartz.CGWindowListCreateImage(
                Quartz.CGRectInfinite, Quartz.kCGWindowListOptionOnScreenOnly,
                Quartz.kCGNullWindowID, Quartz.kCGWindowImageNominalResolution)
        if image is None:
            return None
        return _jpeg(_shrink(image, WIDTH))
    except Exception as exc:
        log.debug("no frame: %s", exc)
        return None


class Stream:
    """The loop. Holds exactly one frame at a time and forgets it when the work stops."""

    def __init__(self, below=None, fps: float = FPS, idle: float = IDLE, on_change=None):
        self.below = below          # a callable giving the window to look beneath, or None
        self.on_change = on_change  # told True when the picture starts and False when it ends
        self.fps = fps
        self.idle = idle
        self._frame: bytes | None = None
        self._stamp = 0.0
        self._until = 0.0
        self._why = "done"          # how the last run ended: finished, or cut short
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self.trouble = ""

    # ---- what the interface asks --------------------------------------------------------------
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def frame(self) -> tuple[bytes | None, float]:
        with self._lock:
            return self._frame, self._stamp

    # ---- turning it on and off ----------------------------------------------------------------
    def touch(self) -> None:
        """Something is happening: keep the picture alive a few seconds longer."""
        self._until = time.monotonic() + self.idle
        self.start()

    def hold(self) -> None:
        """Work is definitely still going: don't let the idle timer end it."""
        self._until = max(self._until, time.monotonic() + self.idle)

    def settle(self, seconds: float) -> None:      # noqa: D401 - see below
        """Let the picture run on a little and then stop by itself.

        A task is finished the moment it has asked for something, not when the something has
        happened: "open google" is done before Chrome is on the screen. Cutting the picture at that
        instant shows you everything except the part you were waiting for."""
        if self.running():
            self._why = "done"
            self._until = time.monotonic() + max(0.0, seconds)

    def start(self) -> None:
        if self.running():
            return
        self._stop.clear()
        self._why = "done"
        self._until = max(self._until, time.monotonic() + self.idle)
        self._thread = threading.Thread(target=self._loop, name="jarvis-live", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """Cut it short - the work was taken away rather than finished."""
        self._why = "cut"
        self._stop.set()
        self._drop()

    def _drop(self) -> None:
        with self._lock:
            self._frame = None      # the last thing it saw does not outlive the work
            self._stamp = 0.0

    def _announce(self, on: bool, why: str = "") -> None:
        try:
            if self.on_change:
                self.on_change(on, why)
        except Exception:
            log.debug("nobody listening for the picture starting or stopping")

    def _loop(self) -> None:
        gap = 1.0 / max(1.0, self.fps)
        self._announce(True)
        while not self._stop.is_set() and time.monotonic() < self._until:
            start = time.monotonic()
            below = None
            try:
                below = self.below() if callable(self.below) else self.below
            except Exception:
                below = None
            shot = grab(below)
            if shot is None:
                if not self.trouble:
                    self.trouble = "I couldn't take a picture of the screen."
            else:
                self.trouble = ""
                with self._lock:
                    self._frame = shot
                    self._stamp = time.time()
            self._stop.wait(max(0.0, gap - (time.monotonic() - start)))
        self._drop()
        self._announce(False, self._why)
