#!/bin/zsh
set -eu
# User-run entry point: use the local proxy already confirmed in this project.
# Never bypass the managed execution environment's network policy.
if [[ "${CODEX_NETWORK_PROXY_ACTIVE:-}" == "1" ]]; then
  print -u2 '请由你在 Mac 本机终端运行此入口；Codex 受管理环境不能切换到本机代理。'
  exit 1
fi
CONSOLE_DIR="${0:A:h}"
cd "$CONSOLE_DIR"
export HTTP_PROXY='http://127.0.0.1:7897'
export HTTPS_PROXY="$HTTP_PROXY"
export http_proxy="$HTTP_PROXY"
export https_proxy="$HTTP_PROXY"
export NO_PROXY='localhost,127.0.0.1,::1'
export no_proxy="$NO_PROXY"
exec ./start.command --restart
