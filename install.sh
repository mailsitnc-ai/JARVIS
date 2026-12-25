#!/usr/bin/env bash
# JARVIS installer for macOS and Linux. The Windows equivalent is install.ps1.
#
#   git clone https://github.com/mailsitnc-ai/JARVIS.git ~/Desktop/JARVIS
#   cd ~/Desktop/JARVIS && ./install.sh
#
# It finds a usable Python, runs the test suite, puts a `jarvis` command on your PATH, and then hands
# over to `jarvis setup` - the interactive part that asks you to paste your API keys.
#
#   --no-tests   skip the suite (it takes about 90 seconds)
#   --no-path    don't install the `jarvis` wrapper
#   --no-setup   stop before the interactive setup
#   --bin DIR    where to put the wrapper (default: ~/.local/bin, or ~/bin if that's already on PATH)
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RUN_TESTS=1; ADD_PATH=1; RUN_SETUP=1; BIN_DIR=""
while [ $# -gt 0 ]; do
    case "$1" in
        --no-tests) RUN_TESTS=0 ;;
        --no-path)  ADD_PATH=0 ;;
        --no-setup) RUN_SETUP=0 ;;
        --bin)      BIN_DIR="${2:-}"; shift ;;
        -h|--help)  sed -n '2,13p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "Unknown option: $1 (try --help)" >&2; exit 2 ;;
    esac
    shift
done

say()  { printf '%s\n' "$*"; }
warn() { printf '\033[33m%s\033[0m\n' "$*"; }
die()  { printf '\033[31m%s\033[0m\n' "$*" >&2; exit 1; }

[ -f "$ROOT/jarvis.py" ] || die "Run this from inside the JARVIS folder (jarvis.py is not next to it)."

# -- 1. find a Python we can actually run on ---------------------------------
# Not just any python3, and not simply the newest. A fresh `brew install python@3.15` becomes the
# `python3` on PATH with no Tcl/Tk and none of the optional wheels, while the older 3.12 next to it has
# both - picking by version alone lands on the one where the panel never opens. So: first pass wants a
# Python 3.10+ that has tkinter, second pass accepts one without it.
pick_python() {
    local require_tk="$1" candidate resolved
    for candidate in "$ROOT/.venv/bin/python3" /opt/homebrew/bin/python3 /usr/local/bin/python3 \
                     /Library/Frameworks/Python.framework/Versions/Current/bin/python3 python3; do
        resolved="$(command -v "$candidate" 2>/dev/null || true)"
        if [ -z "$resolved" ] && [ -x "$candidate" ]; then resolved="$candidate"; fi
        [ -n "$resolved" ] || continue
        "$resolved" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null || continue
        if [ "$require_tk" = 1 ]; then
            "$resolved" -c 'import tkinter' 2>/dev/null || continue
        fi
        printf '%s' "$resolved"
        return 0
    done
    return 1
}

PY="$(pick_python 1 || true)"
[ -n "$PY" ] || PY="$(pick_python 0 || true)"
[ -n "$PY" ] || die "No Python 3.10+ found. macOS: brew install python@3.13   Linux: apt install python3"
say "Python: $PY ($("$PY" -c 'import platform; print(platform.python_version())'))"

if "$PY" -c 'import tkinter' 2>/dev/null; then
    say "  tkinter: yes (the panel window will open)"
else
    warn "  tkinter: no - every command still works, but the panel window won't open."
    warn "           macOS: brew install python-tk   Debian/Ubuntu: sudo apt install python3-tk"
fi

# -- 1b. dependencies, before the suite that would otherwise fail without them --
# This was missing entirely: the installer went straight from "found a Python" to running the tests,
# which import Pillow and numpy, so on a clean machine the suite failed and step 2 killed the install
# before it had done anything at all.
if [ -f "$ROOT/requirements.txt" ]; then
    say ""
    say "Installing dependencies..."
    if "$PY" -m pip install --quiet --disable-pip-version-check -r "$ROOT/requirements.txt" 2>/dev/null \
    || "$PY" -m pip install --quiet --disable-pip-version-check --user -r "$ROOT/requirements.txt" 2>/dev/null; then
        say "  dependencies installed"
    else
        warn "  couldn't install some packages automatically."
        warn "  JARVIS still runs - image and audio features will be the ones missing."
        warn "  To add them yourself:  $PY -m pip install --user -r requirements.txt"
    fi
fi

# -- 2. the suite, because a broken clone should fail here and not at 3am ------
if [ "$RUN_TESTS" = 1 ]; then
    say ""
    say "Running the test suite (about 90s; skip with --no-tests)..."
    # Isolated data dir: the suite stores fake keys and config, and without this it writes them into
    # your real ~/Library/Application Support/JARVIS.
    if JARVIS_DATA_DIR="$(mktemp -d)" "$PY" -m unittest discover -s "$ROOT/tests" -t "$ROOT" -q; then
        say "  tests passed"
    else
        die "Tests failed. Please open an issue with the output above rather than running a broken copy."
    fi
fi

# -- 3. a `jarvis` command on PATH --------------------------------------------
if [ "$ADD_PATH" = 1 ]; then
    if [ -z "$BIN_DIR" ]; then
        case ":$PATH:" in
            *":$HOME/bin:"*) BIN_DIR="$HOME/bin" ;;
            *) BIN_DIR="$HOME/.local/bin" ;;
        esac
    fi
    mkdir -p "$BIN_DIR"
    cat > "$BIN_DIR/jarvis" <<WRAPPER
#!/bin/sh
# Run JARVIS from anywhere. Regenerate with: ./install.sh
exec "$PY" "$ROOT/jarvis.py" "\$@"
WRAPPER
    chmod +x "$BIN_DIR/jarvis"
    say ""
    say "Installed: $BIN_DIR/jarvis"
    case ":$PATH:" in
        *":$BIN_DIR:"*) ;;
        *)  warn "  $BIN_DIR is not on your PATH. Add it:"
            shell_rc="$HOME/.zshrc"; [ -n "${BASH_VERSION:-}" ] && shell_rc="$HOME/.bashrc"
            warn "      echo 'export PATH=\"$BIN_DIR:\$PATH\"' >> $shell_rc && exec \$SHELL" ;;
    esac
fi

# -- 4. hand over to the interactive part -------------------------------------
if [ "$RUN_SETUP" = 1 ]; then
    say ""
    say "Starting setup - it will ask you to paste your API keys (both are free, no card)."
    say ""
    exec "$PY" "$ROOT/jarvis.py" setup
fi

say ""
say "Next:  jarvis setup     paste your API keys and choose what JARVIS may do"
say "       jarvis doctor --live"
