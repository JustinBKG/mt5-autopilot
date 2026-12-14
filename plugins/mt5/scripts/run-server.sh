#!/usr/bin/env bash
# Starts the MT5 MCP server under Windows Python inside Wine, speaking MCP on stdin/stdout.
# Claude Code runs this (see .mcp.json). Nothing here listens on the network.
#
#   MT5_WINEPREFIX  the Wine prefix holding MT5 and Python (default: ~/.mt5)
#   MT5_PYTHON      Windows path of python.exe (default: C:\Python312\python.exe, else the newest one found)
#   MT5_TERMINAL_PATH  Windows path of terminal64.exe (default: the one found in the prefix)
#   MT5_AUTOTRADE_DIR  folder of the unattended runner, holding the STOP file (default: ~/.mt5-autotrade)
set -euo pipefail

export WINEPREFIX="${MT5_WINEPREFIX:-$HOME/.mt5}" WINEDLLOVERRIDES="mscoree,mshtml=${WINEDLLOVERRIDES:+;$WINEDLLOVERRIDES}"
export WINEDEBUG=-all

server="$(realpath "$(dirname "${BASH_SOURCE[0]}")/../server/mt5_server.py")"

# Something is not installed yet: start the same server with the system's Python instead, in
# "setup needed" mode, so Claude still has the tools and can tell the user the exact next step
# (rather than the plugin's tools missing with no explanation).
fail() {
  echo "mt5 plugin: $*" >&2
  command -v python3 >/dev/null || exit 1
  export MT5_SETUP_PROBLEM="$*"
  exec python3 -u "$server"
}

command -v wine >/dev/null || fail "Wine is not installed."
[ -d "$WINEPREFIX/drive_c" ] || fail "MT5 is not installed (no Wine prefix at $WINEPREFIX)."

if [ -n "${MT5_PYTHON:-}" ]; then
  python="$MT5_PYTHON"
elif [ -f "$WINEPREFIX/drive_c/Python312/python.exe" ]; then
  python='C:\Python312\python.exe'
else
  found="$(find "$WINEPREFIX/drive_c" -maxdepth 7 -ipath '*python3*/python.exe' 2>/dev/null | sort | tail -n 1)"
  [ -n "$found" ] || fail "Windows Python is not installed in $WINEPREFIX."
  python="C:${found#"$WINEPREFIX/drive_c"}"
  python="${python//\//\\}"
fi

# Under Wine the MetaTrader5 package cannot find the terminal by itself (error -10003, "not found"):
# give it the path of the terminal installed in this prefix.
if [ -z "${MT5_TERMINAL_PATH:-}" ]; then
  terminal="$(find "$WINEPREFIX/drive_c" -maxdepth 4 -iname terminal64.exe -not -ipath '* Tester/*' 2>/dev/null | head -n 1)"
  if [ -n "$terminal" ]; then
    terminal="C:${terminal#"$WINEPREFIX/drive_c"}"
    export MT5_TERMINAL_PATH="${terminal//\//\\}"
  fi
fi

# The tester copy of MT5 next to it ("<MT5 folder> Tester"), where robots are backtested while MT5
# keeps running (a running MT5 ignores a second start). Hard links: it takes almost no disk space,
# and follows MT5's updates. Its own settings, logs and price history stay separate.
linux_terminal="$(find "$WINEPREFIX/drive_c" -maxdepth 4 -iname terminal64.exe -not -ipath '* Tester/*' 2>/dev/null | head -n 1)"
if [ -n "$linux_terminal" ]; then
  main="$(dirname "$linux_terminal")"
  copy="$main Tester"
  mkdir -p "$copy" 2>/dev/null && for f in terminal64.exe metatester64.exe MetaEditor64.exe; do
    [ -f "$main/$f" ] && ! [ "$main/$f" -ef "$copy/$f" ] && { ln -f "$main/$f" "$copy/$f" 2>/dev/null || cp -f "$main/$f" "$copy/$f"; }
  done 2>/dev/null || true
fi

# The screen MT5 uses (your desktop, or the virtual screen on a server): the tester copy and
# MetaEditor open windows, and with no screen (Claude Code over SSH) they stop at once.
# shellcheck source=display.sh
source "$(dirname "${BASH_SOURCE[0]}")/display.sh"
mt5_display >/dev/null 2>&1 || true

# The stop file: while it exists the server opens nothing new (see scripts/autotrade.sh stop).
# Wine shows the Linux file system as drive Z:.
stop_file="${MT5_AUTOTRADE_DIR:-$HOME/.mt5-autotrade}/STOP"
# Wine does not pass the Linux HOME on: the server needs it for a strategy path such as ~/strategy.md.
export MT5_LINUX_HOME="$HOME"
export MT5_STOP_FILE="Z:${stop_file//\//\\}"

# Wine's Python cannot start when a standard stream is a regular file (WinError 6, "Invalid handle"),
# so stderr always goes through a pipe. Claude Code already gives stdin and stdout as pipes.
exec wine "$python" -u "Z:${server//\//\\}" 2> >(cat >&2)
