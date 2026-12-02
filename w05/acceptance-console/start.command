#!/bin/zsh
set -eu
CONSOLE_DIR="${0:A:h}"
cd "$CONSOLE_DIR"
if [[ -x '../.venv/bin/python' ]]; then
  CONSOLE_PYTHON='../.venv/bin/python'
else
  CONSOLE_PYTHON='../实操工程-v4/.venv/bin/python'
fi
exec "$CONSOLE_PYTHON" launcher.py "$@"
