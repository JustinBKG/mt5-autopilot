#!/usr/bin/env bash
# One-time setup on Ubuntu: a Wine prefix with MetaTrader 5, Windows Python and the
# MetaTrader5 package. Run it yourself, in a terminal:
#
#   bash plugins/mt5/setup/install-ubuntu.sh
#
# Missing system packages (curl, Xvfb for a virtual screen, x11vnc to look at it) and Wine are
# installed with apt, which asks for your Linux password; everything else needs no sudo.
#
# Wine: current MT5 (build 6380 and later) runs only on Wine 11 or newer, from WineHQ (Wine's
# official builds); it hangs on Ubuntu's Wine 9.0 and says "A debugger has been found" on Wine 10.
# But MT5's INSTALLER says "A debugger has been found" on Wine 11. So the installer runs once with a
# private copy of WineHQ's Wine 10 (64-bit part, unpacked in a temporary folder, no sudo), in a
# temporary Wine folder, and the installed MT5 is copied into yours, where Wine 11 runs it.
#
# It downloads only from Ubuntu's archive, WineHQ (Wine), MetaQuotes (MT5), the Python Software
# Foundation's official NuGet package (Python, checked against a pinned SHA-256) and PyPI
# (MetaTrader5, numpy). Works the same on a desktop PC and on a VPS with no screen.
# It never asks for or stores your broker password: you log in inside MT5 afterwards.
set -euo pipefail

PREFIX="${MT5_WINEPREFIX:-$HOME/.mt5}"
PY_VERSION="3.12.10"
MT5_URL="https://download.mql5.com/cdn/web/metaquotes.software.corp/mt5/mt5setup.exe"
# Python as the PSF's NuGet package: a plain 64-bit folder with pip, no installer. The python.org
# installer's launcher is a 32-bit program, which Ubuntu's Wine cannot run without 32-bit support
# (common on a VPS). The hash is NuGet's published one for this version.
PY_URL="https://www.nuget.org/api/v2/package/python/${PY_VERSION}"
PY_SHA256="0eb85c2dfccccf1b17352de4c397f69194035b7d37149eacc16f1147d93de3b8"

# mscoree/mshtml off: Wine never stops to ask about installing Mono or Gecko on a screen nobody sees.
export WINEPREFIX="$PREFIX" WINEARCH=win64 WINEDEBUG=-all WINEDLLOVERRIDES="mscoree,mshtml=${WINEDLLOVERRIDES:+;$WINEDLLOVERRIDES}"
CURRENT="starting"
step() { CURRENT="$*"; printf '\n==> %s\n' "$*"; }
# Any failure: say where, and what to do. Every step skips what is already done, so running
# mt5 install again continues where it stopped.
failed() {
  cat >&2 <<FAILED

mt5 install STOPPED at: $CURRENT
What to do:
  1. Run "mt5 install" again: it skips what is already installed (a download may just have failed).
  2. Still failing? Copy the last lines above into Claude Code and ask what is wrong.
FAILED
}
trap failed ERR

cat <<INTRO
mt5 install: sets up MetaTrader 5 for the mt5-autopilot plugin for Claude Code, in $PREFIX.
It takes 5 to 10 minutes. It may ask your Linux password once (for system packages),
and MT5 may open a window during the install: you can close it. It never asks for your
broker password: that comes later, with "mt5 login".
INTRO

# --force-overwrite: going from WineHQ 10 to 11, a file moves between two WineHQ packages.
apt_install() { sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -q -o Dpkg::Options::=--force-overwrite "$@"; }
. /etc/os-release
case "$ID" in ubuntu|debian) ;; *) ID=ubuntu ;; esac
WINE_FOR_INSTALLER="10.0.0.0~$VERSION_CODENAME-1"
mt5_installed() { find "$PREFIX/drive_c" -maxdepth 4 -iname terminal64.exe -not -ipath '* Tester/*' 2>/dev/null | head -n 1; }
missing=()
command -v curl >/dev/null || missing+=(curl)
command -v gpg >/dev/null || missing+=(gnupg)
command -v Xvfb >/dev/null || missing+=(xvfb)
command -v x11vnc >/dev/null || missing+=(x11vnc)
if [ ${#missing[@]} -gt 0 ]; then
  step "System packages: ${missing[*]} (apt asks for your Linux password)"
  sudo apt-get update -q
  apt_install "${missing[@]}"
fi

# Memory: MT5 alone needs most of 1 GB. Without swap, Linux kills it while it starts.
mem_mb=$(awk '/^MemTotal/ {print int($2/1024)}' /proc/meminfo)
swap_mb=$(awk '/^SwapTotal/ {print int($2/1024)}' /proc/meminfo)
if [ "$mem_mb" -lt 1900 ] && [ "$swap_mb" -lt 1000 ]; then
  step "Memory: $mem_mb MB and no swap"
  echo "MT5 needs about 2 GB. With less, Linux stops it while it starts (MT5 just vanishes)."
  echo "Swap (2 GB of disk used as backup memory) avoids that; 4 GB of memory is better for running for days."
  if [ ! -e /swapfile ] && [ -t 0 ]; then
    read -rp "Add 2 GB of swap now (asks your Linux password)? [Y/n] " answer
    if [[ ! "${answer,,}" =~ ^n ]]; then
      sudo fallocate -l 2G /swapfile && sudo chmod 600 /swapfile && sudo mkswap /swapfile >/dev/null && sudo swapon /swapfile
      grep -q '^/swapfile ' /etc/fstab || echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab >/dev/null
      echo "Swap: $(awk '/^SwapTotal/ {print int($2/1024)}' /proc/meminfo) MB"
    fi
  else
    echo "To add it: sudo fallocate -l 2G /swapfile && sudo chmod 600 /swapfile && sudo mkswap /swapfile && sudo swapon /swapfile && echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab"
  fi
fi

# Disk: a first install needs about 2.5 GB for a while (MT5, Python, the temporary Wine 10).
if [ -z "$(mt5_installed)" ] && [ "$(df --output=avail -m "$HOME" | tail -n 1)" -lt 2500 ]; then
  CURRENT="free disk space (about 2.5 GB is needed in $HOME; df -h shows what is free)"; failed; trap - ERR; exit 1
fi

# WineHQ's package list in apt (needs the Linux password).
winehq_repo() {
  [ -f "/etc/apt/sources.list.d/winehq-$VERSION_CODENAME.sources" ] && return 0
  sudo dpkg --add-architecture i386
  sudo mkdir -pm755 /etc/apt/keyrings
  curl -fsSL --proto '=https' https://dl.winehq.org/wine-builds/winehq.key \
    | sudo gpg --dearmor --yes -o /etc/apt/keyrings/winehq-archive.key
  sudo curl -fsSL --proto '=https' -o "/etc/apt/sources.list.d/winehq-$VERSION_CODENAME.sources" \
    "https://dl.winehq.org/wine-builds/$ID/dists/$VERSION_CODENAME/winehq-$VERSION_CODENAME.sources"
  sudo apt-get update -q
}

# Wine 11 or newer, from WineHQ. Older Wine (Ubuntu's 9.0, WineHQ 10) is replaced.
wine_major() { wine --version 2>/dev/null | sed -n 's/^wine-\([0-9]*\).*/\1/p'; }
upgraded_wine=""
if [ "$(wine_major || true)" = "" ] || [ "$(wine_major)" -lt 11 ]; then
  step "Wine 11 from WineHQ (apt asks for your Linux password)"
  old=()
  for p in wine wine64 wine32:i386 libwine libwine:i386; do
    dpkg -s "$p" >/dev/null 2>&1 && old+=("$p")
  done
  [ ${#old[@]} -gt 0 ] && sudo apt-get remove -y -q "${old[@]}"
  sudo apt-mark unhold winehq-stable wine-stable wine-stable-amd64 wine-stable-i386:i386 >/dev/null 2>&1 || true
  winehq_repo
  # The 32-bit copies of some libraries must match the 64-bit ones: finish any half-done setup.
  apt_install --install-recommends winehq-stable || { sudo dpkg --configure -a; sudo apt-get -f install -y -q -o Dpkg::Options::=--force-overwrite; }
  [ "$(wine_major || echo 0)" -ge 11 ] || { CURRENT="Wine 11 from WineHQ (it did not install)"; failed; trap - ERR; exit 1; }
  upgraded_wine=1
fi
# Temporary files under your home folder, not /tmp: /tmp can be in memory, and they take ~1.5 GB.
mkdir -p "${XDG_CACHE_HOME:-$HOME/.cache}"
work="$(mktemp -d "${XDG_CACHE_HOME:-$HOME/.cache}/mt5-install.XXXXXX")"; trap 'rm -rf "$work"' EXIT
# shellcheck source=../scripts/display.sh
source "$(dirname "${BASH_SOURCE[0]}")/../scripts/display.sh"
mt5_display   # Wine and the MT5 installer need a screen: the desktop, or a virtual one on a VPS

step "Wine prefix at $PREFIX ($(wine --version))"
# A prefix made by the old Wine has no 32-bit part, and the new Wine cannot use it ("could not load
# kernel32.dll"). MT5 never ran in it (it hangs on that Wine), so it is set aside and made again.
if [ -n "$upgraded_wine" ] && [ -d "$PREFIX/drive_c" ] && [ ! -f "$PREFIX/drive_c/windows/syswow64/kernel32.dll" ]; then
  aside="$PREFIX.old-wine-$(date +%Y%m%d%H%M%S)"
  mv "$PREFIX" "$aside"
  echo "The Wine folder made by the old Wine is now $aside; a new one is made. Delete the old one: rm -rf \"$aside\""
fi
if [ ! -d "$PREFIX/drive_c" ]; then
  wineboot -u 2>&1 | grep -v -i 'syswow64' || true
fi
wine reg add 'HKEY_CURRENT_USER\Software\Wine' /v Version /d win10 /f >/dev/null

step "MetaTrader 5"
terminal="$(mt5_installed)"
if [ -z "$terminal" ]; then
  curl -fL --proto '=https' -o "$work/mt5setup.exe" "$MT5_URL"
  echo "Wine 10 for MT5's installer (a private copy, deleted afterwards)..."
  winehq_repo
  mkdir -p "$work/wine10/root"
  (cd "$work/wine10" && apt-get download -q "wine-stable=$WINE_FOR_INSTALLER" "wine-stable-amd64=$WINE_FOR_INSTALLER" >/dev/null)
  for deb in "$work"/wine10/*.deb; do dpkg -x "$deb" "$work/wine10/root"; done
  w10="$work/wine10/root/opt/wine-stable/bin"
  [ -x "$w10/wine64" ] || { CURRENT="MetaTrader 5 (Wine 10 for its installer did not unpack)"; failed; trap - ERR; exit 1; }
  echo "The MetaTrader 5 installer runs now (1 to 5 minutes)."
  (
    export WINEPREFIX="$work/prefix10" PATH="$w10:$PATH"
    "$w10/wine64" wineboot -u >/dev/null 2>&1 || true
    "$w10/wineserver" -w || true
    "$w10/wine64" "$work/mt5setup.exe" /auto >/dev/null 2>&1 &
    # Done when the installer has started MT5 ("terminal64.exe /install") or has exited.
    for _ in $(seq 1 120); do
      sleep 5
      [ -f "$WINEPREFIX/drive_c/Program Files/MetaTrader 5/terminal64.exe" ] || continue
      pgrep -f 'terminal64\.exe /install' >/dev/null && break
      pgrep -f 'mt5setup\.exe' >/dev/null || break
    done
    sleep 5
    "$w10/wineserver" -k || true
  )
  if [ -f "$work/prefix10/drive_c/Program Files/MetaTrader 5/terminal64.exe" ]; then
    mkdir -p "$PREFIX/drive_c/Program Files"
    cp -a "$work/prefix10/drive_c/Program Files/MetaTrader 5" "$PREFIX/drive_c/Program Files/"
  fi
  terminal="$(mt5_installed)"
fi
[ -n "$terminal" ] || { CURRENT="MetaTrader 5 (the installer finished but MT5 is not there)"; echo "MetaTrader 5 did not install. Run mt5 install again; if it fails again, copy the lines above into Claude Code." >&2; failed; trap - ERR; exit 1; }
echo "MT5: $terminal"

step "Windows Python $PY_VERSION"
if [ ! -f "$PREFIX/drive_c/Python312/python.exe" ]; then
  curl -fL --proto '=https' -o "$work/python.nupkg" "$PY_URL"
  echo "$PY_SHA256  $work/python.nupkg" | sha256sum -c --quiet - \
    || { CURRENT="Windows Python (the download is not the expected file)"; failed; trap - ERR; exit 1; }
  python3 -I -c 'import sys, zipfile, os
z = zipfile.ZipFile(sys.argv[1]); dest = sys.argv[2]
for m in z.infolist():
    if m.filename.startswith("tools/") and not m.is_dir():
        out = os.path.join(dest, m.filename[len("tools/"):])
        os.makedirs(os.path.dirname(out), exist_ok=True)
        with z.open(m) as src, open(out, "wb") as dst:
            dst.write(src.read())' "$work/python.nupkg" "$PREFIX/drive_c/Python312"
fi
[ -f "$PREFIX/drive_c/Python312/python.exe" ] || { CURRENT="Windows Python (unpacked, but python.exe is not there)"; failed; trap - ERR; exit 1; }

step "MetaTrader5 package"
# numpy 2.3+ calls ucrtbase.dll functions (crealf) that older Wine lacks, so MetaTrader5 crashes on import.
# numpy 1.26 works with MetaTrader5 on every Wine.
wine 'C:\Python312\python.exe' -m pip install --disable-pip-version-check --no-warn-script-location --no-cache-dir --upgrade MetaTrader5 'numpy<2'
wine 'C:\Python312\python.exe' -c "import MetaTrader5 as m; print('MetaTrader5', m.__version__)"

bash "$(dirname "${BASH_SOURCE[0]}")/../scripts/mt5" link >/dev/null 2>&1 || true
trap - ERR
cat <<NEXT

Done: MetaTrader 5 is installed.
Next:
  1. Log MT5 in to your trade account (a DEMO account to start):
       mt5 login
     It asks your account number, the server and your password, here in the terminal.
  2. If Claude Code is open, restart it (/exit, then claude), then type:  /mt5:status
NEXT
