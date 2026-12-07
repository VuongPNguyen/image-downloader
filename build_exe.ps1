# Builds dist\ImageDownloader.exe, a single-file Windows executable of the GUI.
# Usage:  powershell -ExecutionPolicy Bypass -File .\build_exe.ps1
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

if (-not (Test-Path ".venv")) {
    python -m venv .venv
}
$py = ".\.venv\Scripts\python.exe"
& $py -m pip install --upgrade pip
& $py -m pip install -r requirements-build.txt

& $py -m PyInstaller --noconfirm --clean --onefile --windowed `
    --name ImageDownloader gui.py
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }

Write-Host "Built $PSScriptRoot\dist\ImageDownloader.exe"
