"""The rails Siri runs on - Reminders, Calendar, Messages, calls, Music and Shortcuts.

JARVIS could already do more to this Mac than Siri ever will. What it could not do was any of the small
ordinary things Siri is actually used for: put a reminder somewhere that reaches your phone, say what is
on today, text someone, ring someone, put music on, run the thing you set up in Shortcuts. Its reminders
lived in its own file and died on this machine; Siri's arrive on your wrist.

All of it is already on the Mac and scriptable. This module is the one door to it, so every skill above
gets the same escaping, the same launching, and - the part that matters - the same answer when macOS
says no.

That last point is the whole reason this is a module and not six copies of `osascript -e`. Automation
permission is per-app and per-target: JARVIS is allowed to drive Reminders only once you have said so,
and until then every script fails with -1743, which reads as "Not authorized to send Apple events" and
tells you nothing about where to go. We learned this the expensive way with Input Monitoring: a
permission failure that does not say exactly which switch to flick costs an evening.

Shortcuts is the quiet one worth knowing about. Anything you can build in the Shortcuts app - HomeKit
scenes, Find My, a Focus, a seven-step morning routine - becomes a thing JARVIS can run by name, which
is how it reaches the parts of the Apple world that have no AppleScript at all.
"""
from __future__ import annotations

import datetime as _dt
import re
import subprocess
import sys

# Which app each kind of work talks to, for the permission message when macOS refuses.
APPS = {"reminders": "Reminders", "calendar": "Calendar", "messages": "Messages", "music": "Music"}
LIMIT = 60          # most items we read back in one go: enough for a day, not enough to hang
TIMEOUT = 25.0


def available() -> bool:
    """macOS only. Asked directly rather than through oslayer, because this module is loaded by path
    inside the sandbox, where a relative import has no package to be relative to."""
    return sys.platform == "darwin"


# ---- talking to AppleScript ---------------------------------------------------------------------

def quote(text) -> str:
    """A string AppleScript will read as the text you meant, however it is punctuated.

    Backslashes and quotes are escaped, and real newlines become `& linefeed &` - AppleScript has no
    \\n inside a literal, so a two-line message would otherwise be a syntax error rather than a message.
    """
    body = str(text if text is not None else "")
    safe = body.replace("\\", "\\\\").replace('"', '\\"')
    parts = safe.split("\n")
    if len(parts) == 1:
        return f'"{parts[0]}"'
    return " & linefeed & ".join(f'"{part}"' for part in parts)


def _explain(error: str, app: str) -> str:
    """macOS's refusal, in words that say which switch to flick."""
    if "-1743" in error or "not authorized" in error.lower():
        return (f"macOS hasn't let JARVIS control {app} yet. Open System Settings > Privacy & Security > "
                f"Automation, find JARVIS, and turn on {app}. Then ask me again.")
    if "-1728" in error:
        return f"{app} couldn't find that - check the name and try again."
    if "-600" in error or "isn't running" in error:
        return f"{app} wouldn't start. Open it once by hand and try again."
    first = " ".join(str(error).split())[:200]
    return f"{app} said no: {first}"


def run_script(script: str, app: str = "", timeout: float = TIMEOUT) -> tuple[bool, str]:
    """Run one AppleScript. Returns (worked, output-or-explanation).

    An app that isn't running answers -600 to everything, so it is started once and the script is tried
    again - that is housekeeping, not a failure worth reporting.
    """
    if not available():
        return False, "That only works on a Mac, sir."
    for attempt in (1, 2):
        try:
            done = subprocess.run(["osascript", "-e", script], capture_output=True, text=True,
                                  timeout=timeout)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return False, f"{app or 'That'} didn't answer ({exc})."
        if done.returncode == 0:
            return True, done.stdout.strip()
        error = (done.stderr or "").strip()
        if attempt == 1 and app and ("-600" in error or "isn't running" in error):
            subprocess.run(["open", "-ga", app], capture_output=True, timeout=20)
            continue
        return False, _explain(error, app or "That app")
    return False, _explain("", app or "That app")


def _lines(text: str) -> list[str]:
    return [line for line in str(text or "").splitlines() if line.strip()]


_PAD = ('on pad(n)\n'
        '  set s to n as string\n'
        '  if length of s is 1 then return "0" & s\n'
        '  return s\n'
        'end pad\n')


def _stamp(when: _dt.datetime, name: str = "theDate") -> str:
    """Build an AppleScript date field by field - no date strings, so no locale to get wrong."""
    return (f"set {name} to current date\n"
            f"set year of {name} to {when.year}\n"
            f"set month of {name} to {when.month}\n"
            f"set day of {name} to {when.day}\n"
            f"set time of {name} to {when.hour * 3600 + when.minute * 60}\n")


# ---- reminders (the ones that reach your phone) -------------------------------------------------

def reminder_lists() -> tuple[bool, list[str]]:
    ok, out = run_script('tell application "Reminders" to return name of lists', "Reminders")
    return (True, [p.strip() for p in out.split(",") if p.strip()]) if ok else (False, [out])


def add_reminder(text: str, when: _dt.datetime | None = None, list_name: str = "") -> tuple[bool, str]:
    """Put a reminder in Apple Reminders, so it arrives wherever you are rather than only here."""
    props = f"name:{quote(text)}"
    setup = ""
    if when is not None:
        setup = _stamp(when, "dueDate")
        props += ", due date:dueDate"
    where = f'list {quote(list_name)}' if list_name else "default list"
    script = (f'{setup}tell application "Reminders"\n'
              f'  tell {where} to make new reminder with properties {{{props}}}\n'
              f'end tell\nreturn "ok"')
    ok, out = run_script(script, "Reminders")
    if not ok:
        return False, out
    when_words = f" for {when:%a %d %b at %H:%M}" if when else ""
    return True, f"Added to your Apple Reminders{when_words} - it'll reach your phone too."


def reminders_open(limit: int = LIMIT) -> tuple[bool, list[dict]]:
    """Everything still to do, with its due date if it has one."""
    script = (_PAD +
              'tell application "Reminders"\n'
              '  set out to ""\n'
              '  set found to (reminders whose completed is false)\n'
              f'  set n to count of found\n  if n > {limit} then set n to {limit}\n'
              '  repeat with i from 1 to n\n'
              '    set r to item i of found\n'
              '    set stamp to ""\n'
              '    set d to due date of r\n'
              '    if d is not missing value then\n'
              '      set stamp to (year of d as string) & "-" & my pad(month of d as integer) & "-" & '
              'my pad(day of d) & " " & my pad(hours of d) & ":" & my pad(minutes of d)\n'
              '    end if\n'
              '    set out to out & (name of r) & "\\t" & stamp & linefeed\n'
              '  end repeat\n'
              '  return out\n'
              'end tell')
    ok, out = run_script(script, "Reminders", timeout=40)
    if not ok:
        return False, [{"error": out}]
    items = []
    for line in _lines(out):
        name, _, due = line.partition("\t")
        items.append({"what": name.strip(), "due": due.strip()})
    return True, items


def complete_reminder(text: str) -> tuple[bool, str]:
    script = ('tell application "Reminders"\n'
              f'  set hits to (reminders whose completed is false and name contains {quote(text)})\n'
              '  if (count of hits) is 0 then return "none"\n'
              '  set r to item 1 of hits\n'
              '  set completed of r to true\n'
              '  return name of r\n'
              'end tell')
    ok, out = run_script(script, "Reminders", timeout=40)
    if not ok:
        return False, out
    if out == "none":
        return False, f"Nothing outstanding matching “{text}”, sir."
    return True, f"Ticked off “{out}”."


# ---- calendar -----------------------------------------------------------------------------------

def calendars() -> tuple[bool, list[str]]:
    ok, out = run_script('tell application "Calendar" to return name of calendars', "Calendar")
    return (True, [p.strip() for p in out.split(",") if p.strip()]) if ok else (False, [out])


def events(days: int = 1, now: _dt.datetime | None = None) -> tuple[bool, list[dict]]:
    """What's on, from now until `days` from now."""
    now = now or _dt.datetime.now()
    until = now + _dt.timedelta(days=max(1, int(days)))
    script = (_PAD + _stamp(now, "fromDate") + _stamp(until, "toDate") +
              'tell application "Calendar"\n'
              '  set out to ""\n'
              '  repeat with c in calendars\n'
              '    set found to (every event of c whose start date is greater than fromDate and '
              'start date is less than toDate)\n'
              '    repeat with e in found\n'
              '      set d to start date of e\n'
              '      set stamp to my pad(day of d) & " " & (month of d as string) & " " & '
              'my pad(hours of d) & ":" & my pad(minutes of d)\n'
              '      set out to out & stamp & "\\t" & (summary of e) & "\\t" & (name of c) & linefeed\n'
              '    end repeat\n'
              '  end repeat\n'
              '  return out\n'
              'end tell')
    ok, out = run_script(script, "Calendar", timeout=60)
    if not ok:
        return False, [{"error": out}]
    items = []
    for line in _lines(out):
        bits = line.split("\t")
        items.append({"when": bits[0].strip(), "what": (bits[1] if len(bits) > 1 else "").strip(),
                      "calendar": (bits[2] if len(bits) > 2 else "").strip()})
    return True, sorted(items, key=lambda e: e["when"])


def add_event(title: str, start: _dt.datetime, minutes: int = 60,
              calendar: str = "") -> tuple[bool, str]:
    end = start + _dt.timedelta(minutes=max(5, int(minutes)))
    where = f'calendar {quote(calendar)}' if calendar else "calendar 1"
    script = (_stamp(start, "startsAt") + _stamp(end, "endsAt") +
              'tell application "Calendar"\n'
              f'  tell {where} to make new event with properties '
              f'{{summary:{quote(title)}, start date:startsAt, end date:endsAt}}\n'
              '  return "ok"\n'
              'end tell')
    ok, out = run_script(script, "Calendar", timeout=40)
    return (True, f"In the diary: {title}, {start:%a %d %b at %H:%M}.") if ok else (False, out)


# ---- messages and calls -------------------------------------------------------------------------

def send_imessage(to: str, body: str) -> tuple[bool, str]:
    """Text someone on Apple's own rails. Gated hard by the caller - this never decides to send."""
    script = ('tell application "Messages"\n'
              '  set svc to 1st account whose service type = iMessage\n'
              f'  set who to participant {quote(to)} of svc\n'
              f'  send {quote(body)} to who\n'
              '  return "sent"\n'
              'end tell')
    ok, out = run_script(script, "Messages", timeout=40)
    return (True, f"Sent to {to} on iMessage.") if ok else (False, out)


def lookup_contact(name: str) -> tuple[str, str]:
    """(the name as Contacts has it, a number or email to reach them on) - or ("", "") if unknown.

    "Text Inaya" has to turn into a handle before Messages will do anything with it, and asking him to
    recite a phone number is exactly the drudgery Siri does not make him do. A mobile is preferred over
    a landline; an email is the fallback, because iMessage is happy with one.
    """
    script = ('tell application "Contacts"\n'
              f'  set hits to (every person whose name contains {quote(name)})\n'
              '  if (count of hits) is 0 then return ""\n'
              '  set p to item 1 of hits\n'
              '  set handle to ""\n'
              '  repeat with ph in phones of p\n'
              '    if label of ph contains "mobile" or label of ph contains "iPhone" then set handle to value of ph\n'
              '  end repeat\n'
              '  if handle is "" and (count of phones of p) > 0 then set handle to value of phone 1 of p\n'
              '  if handle is "" and (count of emails of p) > 0 then set handle to value of email 1 of p\n'
              '  return (name of p) & "\\t" & handle\n'
              'end tell')
    ok, out = run_script(script, "Contacts", timeout=30)
    if not ok or not out.strip():
        return "", ""
    who, _, handle = out.partition("\t")
    return who.strip(), handle.strip()


def place_call(number: str) -> tuple[bool, str]:
    """Ring someone. The Mac hands this to your iPhone over Continuity, as Siri would."""
    digits = re.sub(r"[^\d+]", "", str(number or ""))
    if len(digits) < 3:
        return False, "That doesn't look like a number I can ring, sir."
    try:
        subprocess.run(["open", f"tel://{digits}"], capture_output=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, f"Couldn't start the call ({exc})."
    return True, f"Ringing {digits} - your iPhone will take it from here."


# ---- music --------------------------------------------------------------------------------------

_MUSIC = {"play": "play", "pause": "pause", "stop": "pause", "resume": "play",
          "next": "next track", "skip": "next track", "previous": "previous track",
          "back": "previous track"}


def music(action: str, query: str = "") -> tuple[bool, str]:
    """Apple Music: play something by name, or just steer what's already on."""
    if query:
        script = ('tell application "Music"\n'
                  '  activate\n'
                  f'  set hits to (every track of library playlist 1 whose name contains {quote(query)} '
                  f'or artist contains {quote(query)} or album contains {quote(query)})\n'
                  '  if (count of hits) is 0 then return "none"\n'
                  '  play item 1 of hits\n'
                  '  return (name of current track) & " - " & (artist of current track)\n'
                  'end tell')
        ok, out = run_script(script, "Music", timeout=40)
        if not ok:
            return False, out
        if out == "none":
            return False, f"Nothing in your library matching “{query}”, sir."
        return True, f"Playing {out}."
    verb = _MUSIC.get(str(action or "").lower().strip())
    if not verb:
        return False, "Play, pause, next or previous, sir."
    script = f'tell application "Music" to {verb}\ntell application "Music" to return player state as text'
    ok, out = run_script(script, "Music", timeout=30)
    return (True, f"Music {out or verb}.") if ok else (False, out)


def now_playing() -> tuple[bool, str]:
    script = ('tell application "Music"\n'
              '  if it is not running then return "off"\n'
              '  if player state is stopped then return "stopped"\n'
              '  return (name of current track) & " - " & (artist of current track)\n'
              'end tell')
    ok, out = run_script(script, "Music", timeout=20)
    if not ok:
        return False, out
    if out in ("off", "stopped"):
        return True, "Nothing playing, sir."
    return True, f"Playing: {out}."


# ---- shortcuts: the door to everything else -----------------------------------------------------

def shortcut_names() -> list[str]:
    """Every Shortcut on this Mac. Empty is a real answer: he may simply have none yet."""
    try:
        done = subprocess.run(["shortcuts", "list"], capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return []
    return [line.strip() for line in done.stdout.splitlines() if line.strip()]


def match_shortcut(wanted: str) -> str:
    """The Shortcut he meant, matched loosely - nobody says the name exactly."""
    names = shortcut_names()
    asked = " ".join(str(wanted or "").lower().split())
    if not asked:
        return ""
    for name in names:                                   # exact, then contained, then word overlap
        if name.lower() == asked:
            return name
    for name in names:
        if asked in name.lower() or name.lower() in asked:
            return name
    words = {w for w in re.findall(r"[a-z0-9]+", asked) if len(w) > 2}
    best, score = "", 0
    for name in names:
        hits = len(words & set(re.findall(r"[a-z0-9]+", name.lower())))
        if hits > score:
            best, score = name, hits
    return best


def run_shortcut(name: str, text: str = "") -> tuple[bool, str]:
    """Run one by name. Whatever it does - a HomeKit scene, a Focus, Find My - is its business."""
    command = ["shortcuts", "run", name]
    try:
        done = subprocess.run(command, input=(text or None), capture_output=True, text=True, timeout=120)
    except subprocess.TimeoutExpired:
        return False, f"“{name}” is still running after two minutes - leaving it to finish."
    except OSError as exc:
        return False, f"Couldn't run Shortcuts ({exc})."
    if done.returncode != 0:
        detail = " ".join((done.stderr or "").split())[:200]
        return False, f"“{name}” didn't run: {detail or 'Shortcuts gave no reason'}."
    said = " ".join((done.stdout or "").split())[:300]
    return True, f"Ran “{name}”.{(' ' + said) if said else ''}"
