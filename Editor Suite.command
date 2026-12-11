#!/bin/sh
# macOS / Linux twin of "Editor Suite.cmd": double-click (macOS) or run it to start the editor suite.
#   ./"Editor Suite.command" status | stop | site
# Everything it does lives in tools/photo_suite.py. Needs the executable bit once: chmod +x "Editor Suite.command"
cd "$(dirname "$0")" || exit 1
# the venv tools/mac_setup.py makes (~/Projects/.venv: Homebrew's Python takes no pip installs outside one)
PY="$(cd .. && pwd)/.venv/bin/python3"
[ -x "$PY" ] || PY="$(command -v python3 || command -v python)"
exec "$PY" tools/photo_suite.py "$@"
