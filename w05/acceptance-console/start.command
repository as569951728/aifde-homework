#!/bin/zsh
set -eu
CONSOLE_DIR="${0:A:h}"
cd "$CONSOLE_DIR"
exec '../实操工程-v3/.venv/bin/python' launcher.py "$@"
