#!/usr/bin/env bash
# One-time setup on Ubuntu: a Wine prefix with MetaTrader 5, Windows Python and the
# MetaTrader5 package. Run it yourself, in a terminal:
#
#   bash plugins/mt5/setup/install-ubuntu.sh
#
# Missing system packages (Wine, curl, Xvfb for a virtual screen, x11vnc to look at it) are
# installed with apt, which asks for your Linux password once; everything else needs no sudo.
# It downloads only from Ubuntu's archive, MetaQuotes (MT5), python.org (Python) and PyPI
# (MetaTrader5, numpy). Works the same on a desktop PC and on a VPS with no screen.
# It never asks for or stores your broker password: you log in inside MT5 afterwards.
set -euo pipefail

PREFIX="${MT5_WINEPREFIX:-$HOME/.mt5}"
PY_VERSION="3.12.10"
MT5_URL="https://download.mql5.com/cdn/web/metaquotes.software.corp/mt5/mt5setup.exe"
PY_URL="https://www.python.org/ftp/python/${PY_VERSION}/python-${PY_VERSION}-amd64.exe"

export WINEPREFIX="$PREFIX" WINEARCH=win64 WINEDEBUG=-all
step() { printf '\n==> %s\n' "$*"; }

missing=()
command -v wine >/dev/null || missing+=(wine)
command -v curl >/dev/null || missing+=(curl)
command -v Xvfb >/dev/null || missing+=(xvfb)
command -v x11vnc >/dev/null || missing+=(x11vnc)
if [ ${#missing[@]} -gt 0 ]; then
  step "System packages: ${missing[*]} (apt asks for your Linux password)"
  sudo apt-get update -q
  sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -q "${missing[@]}"
fi
work="$(mktemp -d)"; trap 'rm -rf "$work"' EXIT
# shellcheck source=../scripts/display.sh
source "$(dirname "${BASH_SOURCE[0]}")/../scripts/display.sh"
mt5_display   # Wine and the MT5 installer need a screen: the desktop, or a virtual one on a VPS

step "Wine prefix at $PREFIX ($(wine --version))"
if [ ! -d "$PREFIX/drive_c" ]; then
  WINEDLLOVERRIDES="mscoree,mshtml=" wineboot -u
fi
wine reg add 'HKEY_CURRENT_USER\Software\Wine' /v Version /d win10 /f >/dev/null

step "MetaTrader 5"
terminal="$(find "$PREFIX/drive_c" -maxdepth 4 -iname terminal64.exe 2>/dev/null | head -n 1)"
if [ -z "$terminal" ]; then
  curl -fL --proto '=https' -o "$work/mt5setup.exe" "$MT5_URL"
  echo "The MetaTrader 5 installer runs now; MT5 may open when it finishes. You can close it."
  # The installer can exit non-zero even when it worked: check for terminal64.exe instead.
  wine "$work/mt5setup.exe" /auto || true
  wineserver -w || true
  terminal="$(find "$PREFIX/drive_c" -maxdepth 4 -iname terminal64.exe 2>/dev/null | head -n 1)"
fi
[ -n "$terminal" ] || { echo "MT5 did not install. See the README's troubleshooting."; exit 1; }
echo "MT5: $terminal"

step "Windows Python $PY_VERSION"
if [ ! -f "$PREFIX/drive_c/Python312/python.exe" ]; then
  curl -fL --proto '=https' -o "$work/python.exe" "$PY_URL"
  wine "$work/python.exe" /quiet InstallAllUsers=0 'TargetDir=C:\Python312' PrependPath=0 \
    Include_launcher=0 Include_test=0 Include_doc=0 Include_tcltk=0 Shortcuts=0 || true
  wineserver -w || true
fi
[ -f "$PREFIX/drive_c/Python312/python.exe" ] || { echo "Python did not install. See the README's troubleshooting."; exit 1; }

step "MetaTrader5 package"
# numpy 2.3+ calls ucrtbase.dll functions (crealf) that Wine 9.0 lacks, so MetaTrader5 crashes on import.
# numpy 1.26 works with MetaTrader5 and Wine 9.0.
wine 'C:\Python312\python.exe' -m pip install --disable-pip-version-check --no-cache-dir --upgrade MetaTrader5 'numpy<2'
wine 'C:\Python312\python.exe' -c "import MetaTrader5 as m; print('MetaTrader5', m.__version__)"

bash "$(dirname "${BASH_SOURCE[0]}")/../scripts/mt5" link >/dev/null 2>&1 || true
cat <<NEXT

Done. Next:
  1. Log MT5 in to your account (asks login, server and password here, turns on Algo Trading):
       mt5 login
  2. In Claude Code: /mt5:status
NEXT
