# Builds dist\DeskSwitchAgent.exe (single file, no console, tray icon).
# Usage (from agent\):  powershell -ExecutionPolicy Bypass -File packaging\build_windows.ps1
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")
$py = if (Test-Path "..\.venv\Scripts\python.exe") { "..\.venv\Scripts\python.exe" } else { "python" }

& $py -m pip install -q -e ".[tray]" pyinstaller
& $py packaging\make_icon.py build\icons
& $py -m PyInstaller --noconfirm --clean --onefile --windowed `
    --name DeskSwitchAgent `
    --icon (Resolve-Path build\icons\icon.ico).Path `
    --hidden-import pystray._win32 `
    --distpath dist --workpath build\pyinstaller --specpath build `
    packaging\launcher.py
Get-Item dist\DeskSwitchAgent.exe | Select-Object FullName, Length
