#!/bin/sh
# DevToolbox launcher (clean-room desktop app)
cd "$(dirname "$0")" || exit 1
exec python3 -m devtoolbox.app "$@"
