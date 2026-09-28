#!/bin/bash
# Build a native macOS app bundle (JARVIS.app) that runs the existing JARVIS daemon as a real app, so
# macOS grants it FULL, PERSISTENT hardware access (camera, microphone, folders) attributed to "JARVIS"
# instead of a faceless detached python process. No rewrite - it wraps the same Python engine.
#
# Uses `osacompile` to create a properly-structured, launchable app (a shell-script main executable is
# rejected by recent macOS with LaunchServices error -10669). The applet stays open, and the engine is
# started from it, so TCC attributes camera/mic/keyboard access to JARVIS.app rather than to a faceless
# python.
#
# Staying open is what makes a second click work. macOS does not re-run an app that is already running:
# it sends it a "reopen" event. An applet blocked inside `do shell script` can never read that event, so
# clicking JARVIS did nothing at all - which is why the engine is started in the background here and the
# applet goes back to idling, ready to be clicked again.
#
# Usage:  bash scripts/make_macos_app.sh            (creates ~/Desktop/JARVIS.app)
set -e

if [ "$(uname)" != "Darwin" ]; then echo "Run this on the Mac."; exit 1; fi

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PY="$(command -v python3.12 || command -v python3)"
# The engine must not run as "Python 3.12". macOS decides who is asking for the camera, the
# microphone and the keyboard from the bundle the running executable sits in, and python.org's
# interpreter sits inside its own Python.app - so a permission granted to JARVIS does not cover it,
# and System Settings lists a bare "Python 3.12" nobody recognises. The fix is the same one the
# window uses: a symlink to the interpreter INSIDE this bundle, so the engine is JARVIS.
REAL_PY="$("$PY" -c "import os, sys; inner = os.path.join(sys.prefix, 'Resources/Python.app/Contents/MacOS/Python'); print(os.path.realpath(inner if os.path.isfile(inner) else sys.executable))")"
APP="${1:-$HOME/Desktop/JARVIS.app}"
ICNS="${2:-$ROOT/ui/JARVIS.icns}"
[ -n "$PY" ] || { echo "No python3.12/python3 found."; exit 1; }
echo "Repo: $ROOT"; echo "Python: $PY -> $REAL_PY"; echo "App: $APP"

rm -rf "$APP"

# --- 1) a real launchable app via osacompile (Apple-signed applet runner as the executable) ----------
SCPT="$(mktemp -t jarvis-XXXX).applescript"
cat > "$SCPT" <<APPLESCRIPT
on logPath()
	return (POSIX path of (path to library folder from user domain)) & "Logs/JARVIS.log"
end logPath

-- Anything that goes wrong here is invisible: this is a background app, and an unhandled error puts
-- up a dialog nobody can see. So everything is caught, and written where it can be read.
on note_(trouble)
	try
		do shell script "printf '%s\\n' " & quoted form of ("applet: " & trouble) & " >> " & ¬
			quoted form of logPath()
	end try
end note_

-- Summon JARVIS if he is already up, and start him if he is not. Either way, return promptly: a
-- handler that never returns is a handler that can't be called a second time.
on jarvis()
	set repo to quoted form of "$ROOT"
	set py to quoted form of "$PY"
	-- The interpreter inside this bundle. To macOS, an engine started through it is JARVIS asking
	-- for the camera and the keyboard - not an anonymous "Python 3.12" in System Settings.
	set ours to quoted form of "$APP/Contents/MacOS/jarvis"
	-- \`jarvis.py desk\` asks the running engine to put its window on the screen and says so by
	-- exiting 0. Nothing running, nothing to ask: start the engine in the background instead, with
	-- both its streams in the log so this shell can finish.
	set cmd to "cd " & repo & " && if " & py & " jarvis.py desk >/dev/null 2>&1; then exit 0; fi; " & ¬
		"nohup " & ours & " jarvis.py daemon >> " & quoted form of logPath() & " 2>&1 &"
	do shell script cmd
end jarvis

on run
	try
		jarvis()
	on error trouble
		note_(trouble)
	end try
end run

-- A click on an app that is already running arrives here.
on reopen
	try
		jarvis()
	on error trouble
		note_(trouble)
	end try
end reopen

-- Stay open, doing nothing, so that there is something for a click to reach.
on idle
	return 120
end idle
APPLESCRIPT
osacompile -s -o "$APP" "$SCPT"
rm -f "$SCPT"

# --- 2) patch Info.plist: identity, background-agent, and the privacy usage strings -------------------
P="$APP/Contents/Info.plist"
set_key() { /usr/libexec/PlistBuddy -c "Add :$1 $2 $3" "$P" 2>/dev/null || /usr/libexec/PlistBuddy -c "Set :$1 $3" "$P"; }
# the reactor, at every size macOS asks for
if [ -f "$ICNS" ]; then cp "$ICNS" "$APP/Contents/Resources/applet.icns"; fi
set_key CFBundleIdentifier string com.jarvis.assistant
set_key CFBundleName string JARVIS
set_key CFBundleDisplayName string JARVIS
set_key LSUIElement bool true
/usr/libexec/PlistBuddy -c "Add :NSCameraUsageDescription string JARVIS uses the camera when you ask for a photo or to identify what you are holding." "$P" 2>/dev/null || true
/usr/libexec/PlistBuddy -c "Add :NSMicrophoneUsageDescription string JARVIS uses the microphone for voice features you enable." "$P" 2>/dev/null || true
/usr/libexec/PlistBuddy -c "Add :NSDesktopFolderUsageDescription string JARVIS reads and writes files on your Desktop when you ask it to." "$P" 2>/dev/null || true
/usr/libexec/PlistBuddy -c "Add :NSDocumentsFolderUsageDescription string JARVIS reads and writes files in your Documents when you ask it to." "$P" 2>/dev/null || true
/usr/libexec/PlistBuddy -c "Add :NSDownloadsFolderUsageDescription string JARVIS reads and writes files in your Downloads when you ask it to." "$P" 2>/dev/null || true
/usr/libexec/PlistBuddy -c "Add :NSAppleEventsUsageDescription string JARVIS controls apps like your browser and Terminal to carry out tasks you ask for." "$P" 2>/dev/null || true

# --- 3) the interpreter, inside the bundle, so the engine runs as JARVIS ------------------------------
ln -sfn "$REAL_PY" "$APP/Contents/MacOS/jarvis"

# --- 4) re-sign ad-hoc so the edited bundle stays valid and permissions persist -----------------------
codesign --force --sign - "$APP" >/dev/null 2>&1 && echo "Signed (ad-hoc)." || echo "codesign skipped."

echo
echo "Built $APP"
echo "Next:"
echo "  1. Quit the terminal daemon:  $PY $ROOT/jarvis.py stop"
echo "  2. Launch it:                 open \"$APP\""
echo "  3. Grant JARVIS (prompts, or System Settings > Privacy & Security): Camera, Microphone,"
echo "     Accessibility (hotkey + docking), Screen Recording."
echo "  4. Summon (Ctrl+Shift+J) and try 'take a photo' - macOS prompts for JARVIS, then remembers it."
echo "     Check the shortcuts really arrive with: $PY $ROOT/jarvis.py shortcuts"
echo "  Logs: ~/Library/Logs/JARVIS.log"
