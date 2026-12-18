#!/bin/sh
# DevToolbox cross-platform GUI launcher (pywebview + Monaco frontend)
cd "$(dirname "$0")" || exit 1
exec python3 -m devtoolbox.webapp "$@"
