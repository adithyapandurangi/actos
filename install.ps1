# ActOS for Windows: installer (DRAFT, 5.7).
# Not yet tested on a real Windows computer. Today ActOS on Windows can show its window, keep your tasks, read
# email and calendar, talk to the brains and open files and links. Screen control, typing, Wi-Fi, installing
# apps and running commands still need Ubuntu and say "not on Windows yet".
#
# Run in PowerShell (no admin needed):   powershell -ExecutionPolicy Bypass -File install.ps1

$ErrorActionPreference = "Stop"
$Here = Split-Path -Parent $MyInvocation.MyCommand.Path
$App  = Join-Path $env:LOCALAPPDATA "ActOS"
function Say($t) { Write-Host "==> $t" -ForegroundColor Cyan }

# 1. Python 3.12 and Ollama through winget (comes with Windows 10 and 11)
if (-not (Get-Command py -ErrorAction SilentlyContinue)) {
    Say "Installing Python 3.12"
    winget install --id Python.Python.3.12 -e --silent --accept-package-agreements --accept-source-agreements
}
if (-not (Get-Command ollama -ErrorAction SilentlyContinue)) {
    Say "Installing Ollama (runs the brains on this computer)"
    winget install --id Ollama.Ollama -e --silent --accept-package-agreements --accept-source-agreements
}

# 2. Copy ActOS. Your data stays in your user folder (.actos), separate from the program.
Say "Copying ActOS to $App"
New-Item -ItemType Directory -Force -Path $App | Out-Null
Copy-Item -Recurse -Force (Join-Path $Here "app\*") $App
Copy-Item -Force (Join-Path $Here "VERSION") $App
if (Test-Path (Join-Path $Here "config")) { Copy-Item -Recurse -Force (Join-Path $Here "config") $App }

# 3. Python packages (the same as on Ubuntu, plus pywebview for the window)
$Venv = Join-Path $App "venv"
if (-not (Test-Path (Join-Path $Venv "Scripts\python.exe"))) { py -3.12 -m venv $Venv }
$Py = Join-Path $Venv "Scripts\python.exe"
& $Py -m pip install --upgrade pip
& $Py -m pip install icalendar python-dateutil anthropic requests faster-whisper sounddevice numpy rich python-docx `
    onnxruntime scipy scikit-learn tqdm pillow kokoro-onnx qrcode noisereduce chromadb cryptography psutil pywebview playwright
$env:PLAYWRIGHT_BROWSERS_PATH = Join-Path $App "browsers"
& $Py -m playwright install chromium
& $Py -m pip install sherpa-onnx
& $Py -m pip install --no-deps openwakeword

# 4. Brains
$Fast  = if ($env:ACT_LOCAL_MODEL) { $env:ACT_LOCAL_MODEL } else { "qwen3:4b-instruct-2507-q4_K_M" }
$Embed = "nomic-embed-text"
Say "Downloading the brains (a few GB; this continues later if the connection drops)"
foreach ($m in @($Fast, $Embed)) { try { ollama pull $m } catch { Write-Host "  Couldn't download $m now. ActOS gets it later." } }

# 5. Settings: kept if you have them, made from the example otherwise
$EnvFile = Join-Path $App "actos.env"
if (-not (Test-Path $EnvFile)) {
    (Get-Content (Join-Path $Here "actos.env.example")) -replace '^ACT_LOCAL_MODEL=.*', "ACT_LOCAL_MODEL=$Fast" |
        Set-Content -Encoding UTF8 $EnvFile
}

# 6. A starter that reads the settings before every start and restarts ActOS if it ever stops
$Run = Join-Path $App "run.ps1"
@"
`$App = '$App'
while (`$true) {
    Get-Content (Join-Path `$App 'actos.env') | Where-Object { `$_ -match '^\s*ACT_\w+=' } | ForEach-Object {
        `$k, `$v = `$_ -split '=', 2
        [Environment]::SetEnvironmentVariable(`$k.Trim(), `$v.Trim().Trim('"'), 'Process')
    }
    `$env:OS_ENV_PREFIX = 'ACT'; `$env:ACT_DIR = `$App
    `$env:PLAYWRIGHT_BROWSERS_PATH = Join-Path `$App 'browsers'
    & (Join-Path `$App 'venv\Scripts\python.exe') (Join-Path `$App 'actos_main.py')
    Start-Sleep -Seconds 3
}
"@ | Set-Content -Encoding UTF8 $Run

# 7. Start with Windows (Startup folder), and a Start menu entry for the window
$Shell = New-Object -ComObject WScript.Shell
$Startup = [Environment]::GetFolderPath("Startup")
$s = $Shell.CreateShortcut((Join-Path $Startup "ActOS.lnk"))
$s.TargetPath = "powershell.exe"
$s.Arguments = "-WindowStyle Hidden -ExecutionPolicy Bypass -File `"$Run`""
$s.Save()
$Programs = [Environment]::GetFolderPath("Programs")
$w = $Shell.CreateShortcut((Join-Path $Programs "ActOS.lnk"))
$w.TargetPath = Join-Path $Venv "Scripts\pythonw.exe"
$w.Arguments = "`"$(Join-Path $App 'window.py')`""
$w.WorkingDirectory = $App
$w.Save()

Say "Done. Starting ActOS."
Start-Process powershell.exe -ArgumentList "-WindowStyle Hidden -ExecutionPolicy Bypass -File `"$Run`""
Start-Sleep -Seconds 5
Start-Process (Join-Path $Venv "Scripts\pythonw.exe") -ArgumentList "`"$(Join-Path $App 'window.py')`"" -WorkingDirectory $App
