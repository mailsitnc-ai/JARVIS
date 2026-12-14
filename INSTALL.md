# Installing JARVIS

Three commands on any platform: get the code, run the installer, answer the setup questions.
The installer runs the test suite before it changes anything, so a broken clone fails here rather
than at 3am.

| | macOS / Linux | Windows |
| --- | --- | --- |
| Installer | `./install.sh` | `.\install.ps1 -AddToPath` |
| Interactive setup | `jarvis setup` | `jarvis setup` |
| Needs | Python 3.10+ | Python 3.10+ |

## 1. Get the code

```bash
git clone https://github.com/mailsitnc-ai/JARVIS.git ~/Desktop/JARVIS
cd ~/Desktop/JARVIS
```

```powershell
git clone https://github.com/mailsitnc-ai/JARVIS.git $HOME\Desktop\JARVIS
cd $HOME\Desktop\JARVIS
```

No Git? Download the ZIP from the repository's green **Code** button and unpack it.

## 2. Run the installer

```bash
./install.sh
```

```powershell
.\install.ps1 -AddToPath
```

It finds a usable Python (preferring one that has Tcl/Tk, so the panel window works), runs the
**1,180-odd tests** against a throwaway data directory, installs a `jarvis` command on your PATH, and
then hands straight over to setup.

Flags, if you want to steer it: `--no-tests` / `-NoTests`, `--no-path` / (omit `-AddToPath`),
`--no-setup` / `-NoSetup`, and `--bin DIR` to choose where the `jarvis` wrapper goes.

## 3. Setup asks you six things

`jarvis setup` runs automatically at the end of the installer. Re-run it any time — nothing it does is
one-way, and every step prints the command that changes it later.

1. **What you're running on** — Python version, whether `tkinter` is there, where your data will live.
2. **Optional dependencies** — camera/vision and browser control. The assistant itself is standard
   library only, so you can decline and still have a working JARVIS.
3. **API keys** — the part that matters. See below.
4. **The local model** — Ollama, the offline fallback that answers when the cloud is rate-limited or
   absent.
5. **Permissions** — all 16 capabilities start at `ask`. You can leave them exactly as they are.
6. **Everything else** — Google Drive/Gmail, WhatsApp, voice, autonomy, start-at-sign-in.

Skip the whole thing with `jarvis setup --defaults`, or jump straight to the keys with
`jarvis setup --keys-only`.

## The API keys

Both cloud tiers are free and need no card. JARVIS works with neither — it just falls back to a 0.5B
local model, which is noticeably less clever.

| Provider | Get a key at | Free tier | Used for |
| --- | --- | --- | --- |
| **Groq** | [console.groq.com/keys](https://console.groq.com/keys) | ~1,000 calls/day, ~500 tok/s | the fast default |
| **Gemini** | [aistudio.google.com/apikey](https://aistudio.google.com/apikey) | ~15 calls/min, no card | reasoning, and **vision** (photos, screen) |

Setup prompts for each in turn and **verifies it with a real API call** before moving on. That matters
more than it sounds: everywhere else in JARVIS a revoked or wrong-project key looks identical to a good
one — `jarvis doctor` shows a tick because a key is *present* — and then every request silently falls
through to the next provider. Setup tells you `HTTP 401: Invalid API Key` while you still have the
browser tab open, and offers to remove a key that doesn't work rather than leave it looking healthy.

Pasting notes:

- The prompt is **hidden** — nothing appears as you type. That is normal; press Enter after pasting.
- Use **Cmd+V** on macOS, **right-click** or **Ctrl+Shift+V** on Windows and Linux. `Ctrl+V` does not
  paste in most terminals; it inserts a literal control character, which setup detects and rejects
  rather than storing.
- If a hidden paste won't take at all: `jarvis setup --keys-only --show` pastes visibly.

Add, replace or remove one later without the wizard:

```bash
jarvis setkey groq           # paste a new one (hidden)
jarvis setkey gemini --show  # paste visibly
jarvis setkey groq --clear   # remove
jarvis setkey                # walk every provider, Enter to skip one
```

### Where keys are stored, and what beats them

| Platform | Location | Protection |
| --- | --- | --- |
| Windows | `%APPDATA%\JARVIS\keys.json` | DPAPI — only your Windows account can read it |
| macOS | `~/Library/Application Support/JARVIS/keys.json` | `chmod 600`, base64-obfuscated — **not** encryption |
| Linux | `~/.config/JARVIS/keys.json` (or `$XDG_CONFIG_HOME/JARVIS`) | `chmod 600`, base64-obfuscated — **not** encryption |

Off Windows there is no OS keychain behind this, so for anything you consider sensitive prefer the
environment variable:

```bash
export GROQ_API_KEY=...
export GEMINI_API_KEY=...
```

**An environment variable always wins over a stored key.** This is the single most confusing failure in
JARVIS: with a stale `export` in your shell profile, a key you paste is stored, confirmed, and then
never used. Setup warns when it sees one. To check by hand:

```bash
echo "groq=[$GROQ_API_KEY] gemini=[$GEMINI_API_KEY]"
```

Empty brackets mean nothing is shadowing your stored keys.

## 4. Check it worked

```bash
jarvis doctor --live
```

`--live` sends one real request down the whole chain, so it reports what actually answers rather than
what is merely configured. Then:

```bash
jarvis ask "what can you do"
jarvis on
```

## Optional extras

```bash
jarvis google setup          # Drive + Gmail, read-only, with your own free OAuth client
jarvis setkey whatsapp       # answer WhatsApp from your phone (Meta Cloud API token)
jarvis config --set voice.enabled=true    # say "Jarvis, ..." out loud
jarvis startup enable        # start at sign-in and stay up
jarvis autonomy on           # let it act without asking first
```

The local model, if setup reported it missing:

```bash
brew install ollama                                   # macOS
curl -fsSL https://ollama.com/install.sh | sh         # Linux
winget install -e --id Ollama.Ollama --scope user     # Windows
ollama pull qwen2.5-coder:0.5b-instruct-q8_0          # 531 MB, one time
```

## Troubleshooting

**`jarvis: command not found`** — the wrapper's directory isn't on your PATH. The installer prints the
exact `export PATH=...` line for your shell; add it and run `exec $SHELL`. Or skip the wrapper entirely
and use `python3 jarvis.py <command>` from the JARVIS folder.

**`externally-managed-environment` from pip** — that Python refuses `--user` installs. Make a venv
(`python3 -m venv .venv && .venv/bin/pip install -r requirements.txt`) or add
`--break-system-packages`. The core assistant needs no packages at all, so declining is fine.

**The panel window never opens** — your Python has no Tcl/Tk. `brew install python-tk` on macOS,
`sudo apt install python3-tk` on Debian/Ubuntu. Every command still works from the terminal meanwhile.

**A key that worked yesterday stopped** — check the env-var shadowing above, then re-verify with
`jarvis doctor --live`. If a provider reports 401/403, re-paste it: `jarvis setkey <provider>`.

**macOS permission prompts** — Screen Recording, Microphone, Camera, Accessibility and Automation are
granted per app in System Settings ▸ Privacy & Security. See [SETUP-MAC.md](SETUP-MAC.md) for which
feature needs which.
