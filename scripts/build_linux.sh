#!/bin/sh
# Build a Linux onedir bundle (run on Ubuntu; PyInstaller does not cross-compile).
set -eu
cd "$(dirname "$0")/.."
python3 -m pip install --upgrade pyinstaller -r requirements.txt
python3 -m PyInstaller --noconfirm --clean --onedir --name DevToolbox \
  --add-data "devtoolbox/webui:devtoolbox/webui" \
  --add-data "devtoolbox/data:devtoolbox/data" \
  --collect-all lxml --collect-all webview \
  --hidden-import devtoolbox.webapp \
  webapp_entry.py
echo "Built: dist/DevToolbox/DevToolbox"
