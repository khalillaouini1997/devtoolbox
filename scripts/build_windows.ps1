# Build a Windows onedir bundle (run on Windows; PyInstaller does not cross-compile).
# Requires the Microsoft WebView2 runtime on the target machine (preinstalled on Windows 11).
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")
python -m pip install --upgrade pyinstaller -r requirements.txt
python -m PyInstaller --noconfirm --clean --windowed --onedir --name DevToolbox `
  --add-data "devtoolbox/webui;devtoolbox/webui" `
  --add-data "devtoolbox/data;devtoolbox/data" `
  --collect-all lxml --collect-all webview `
  --hidden-import devtoolbox.webapp `
  webapp_entry.py
Write-Host "Built: dist\DevToolbox\DevToolbox.exe"
