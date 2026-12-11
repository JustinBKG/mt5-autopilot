#!/usr/bin/env bash
# Opens the MT5 terminal installed by install-ubuntu.sh, on your desktop if there is one,
# otherwise on a virtual screen (see scripts/display.sh). Extra arguments go to MT5,
# for example /config:<file> (setup/login-mt5.sh uses that).
set -euo pipefail
export WINEPREFIX="${MT5_WINEPREFIX:-$HOME/.mt5}" WINEDEBUG=-all
# shellcheck source=../scripts/display.sh
source "$(dirname "${BASH_SOURCE[0]}")/../scripts/display.sh"
terminal="$(find "$WINEPREFIX/drive_c" -maxdepth 4 -iname terminal64.exe -not -ipath '* Tester/*' 2>/dev/null | head -n 1)"
[ -n "$terminal" ] || { echo "MT5 is not installed yet: run \"mt5 install\" first."; exit 1; }
mt5_display
nohup wine "$terminal" "$@" >/dev/null 2>&1 &
echo "MT5 is starting (screen $DISPLAY); it is ready in about a minute."
echo "It logs in by itself if you ran \"mt5 login\" before; if not, run \"mt5 login\" now."
