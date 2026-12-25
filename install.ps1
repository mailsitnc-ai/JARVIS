# JARVIS installer for Windows. Run from PowerShell:  .\install.ps1 [-AddToPath] [-Startup] [-NoSetup]
#   -AddToPath  lets you type `jarvis` from any terminal (adds this folder to your user PATH)
#   -Startup    starts JARVIS in the background at sign-in so Ctrl+Alt+J always works
#   -NoTests    skip the test suite
#   -NoSetup    stop before the interactive setup (keys, model, permissions)
# The macOS/Linux equivalent is install.sh.
param([switch]$AddToPath, [switch]$Startup, [switch]$NoTests, [switch]$NoSetup)
$ErrorActionPreference = "Stop"
$root = $PSScriptRoot

$candidates = @(
    "$root\.venv\Scripts\python.exe",
    "$env:LOCALAPPDATA\Programs\Python\Python313\python.exe",
    "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe",
    "$env:ProgramFiles\Python313\python.exe",
    "$env:ProgramFiles\Python312\python.exe"
)
$py = $candidates | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $py) {
    Write-Host "Python 3.10+ was not found. Install it, then run this script again:" -ForegroundColor Yellow
    Write-Host "    winget install -e --id Python.Python.3.13"
    exit 1
}
Write-Host "Python: $py"

& $py -c "import sys, tkinter; assert sys.version_info >= (3, 10)"
if ($LASTEXITCODE -ne 0) {
    Write-Host "This Python is older than 3.10 or was installed without Tcl/Tk (tkinter)." -ForegroundColor Yellow
    exit 1
}

# Dependencies BEFORE the suite that imports them. Without this the tests failed on a clean machine
# for a missing Pillow or numpy, and the block below killed the install before it had done anything.
$req = Join-Path $root "requirements.txt"
if (Test-Path $req) {
    Write-Host "Installing dependencies..."
    & $py -m pip install --quiet --disable-pip-version-check -r $req 2>$null
    if ($LASTEXITCODE -ne 0) {
        & $py -m pip install --quiet --disable-pip-version-check --user -r $req 2>$null
    }
    if ($LASTEXITCODE -ne 0) {
        Write-Host "  couldn't install some packages automatically." -ForegroundColor Yellow
        Write-Host "  JARVIS still runs - image and audio features will be the ones missing." -ForegroundColor Yellow
        Write-Host "  To add them yourself:  $py -m pip install --user -r requirements.txt" -ForegroundColor Yellow
    } else {
        Write-Host "  dependencies installed"
    }
}

if (-not $NoTests) {
    Write-Host "Running tests (skip with -NoTests)..."
    # Isolated data dir: the suite stores fake keys and config, and without this it writes them straight
    # into the real %APPDATA%\JARVIS - overwriting the keys of anyone installing over an existing copy.
    $scratch = Join-Path ([System.IO.Path]::GetTempPath()) ("jarvis-install-" + [guid]::NewGuid().ToString("N"))
    New-Item -ItemType Directory -Path $scratch -Force | Out-Null
    $savedDataDir = $env:JARVIS_DATA_DIR
    $env:JARVIS_DATA_DIR = $scratch
    try {
        & $py -m unittest discover -s "$root\tests" -t "$root" -q
        $failed = $LASTEXITCODE -ne 0
    } finally {
        $env:JARVIS_DATA_DIR = $savedDataDir
        Remove-Item -Recurse -Force $scratch -ErrorAction SilentlyContinue
    }
    if ($failed) {
        Write-Host "Tests failed. Please open an issue with the output above rather than running a broken copy." -ForegroundColor Red
        exit 1
    }
}

if ($AddToPath) {
    $userPath = [Environment]::GetEnvironmentVariable("Path", "User")
    if (($userPath -split ";") -notcontains $root) {
        [Environment]::SetEnvironmentVariable("Path", (@($userPath, $root) | Where-Object { $_ }) -join ";", "User")
        Write-Host "Added $root to your PATH. Open a new terminal to use 'jarvis'."
    }
}
if ($Startup) { & "$root\jarvis.cmd" startup enable }

if (-not $NoSetup) {
    Write-Host ""
    Write-Host "Starting setup - it will ask you to paste your API keys (both are free, no card)." -ForegroundColor Cyan
    Write-Host ""
    & $py "$root\jarvis.py" setup
    exit $LASTEXITCODE
}

Write-Host ""
Write-Host "Next steps:" -ForegroundColor Cyan
Write-Host "  jarvis setup            paste your API keys and choose what JARVIS may do"
Write-Host "  winget install -e --id Ollama.Ollama --scope user     local AI runtime (free, offline)"
Write-Host "  ollama pull qwen2.5-coder:0.5b-instruct-q8_0         the local model, 531 MB"
Write-Host "  jarvis doctor --live    check everything end to end"
Write-Host "  jarvis on               open JARVIS in the 60/40 split, then Ctrl+Alt+J toggles it"
