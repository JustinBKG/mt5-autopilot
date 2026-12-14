#!/usr/bin/env bash
# Closes MT5 properly, like File > Exit, so it saves its settings; kills it only if it does not
# close within 30 seconds. Used wherever the plugin restarts MT5 (mt5 login, robots).
set -uo pipefail
export WINEPREFIX="${MT5_WINEPREFIX:-$HOME/.mt5}" WINEDEBUG=-all WINEDLLOVERRIDES="mscoree,mshtml=${WINEDLLOVERRIDES:+;$WINEDLLOVERRIDES}"
running() { pgrep -f 'MetaTrader 5.terminal64\.exe' >/dev/null; }
running || exit 0
timeout 20 wine taskkill /im terminal64.exe >/dev/null 2>&1 || true
for _ in $(seq 1 30); do running || exit 0; sleep 1; done
pkill -f 'MetaTrader 5.terminal64\.exe' 2>/dev/null || true
for _ in $(seq 1 10); do running || exit 0; sleep 1; done
pkill -9 -f 'MetaTrader 5.terminal64\.exe' 2>/dev/null || true
