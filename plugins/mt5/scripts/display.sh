#!/usr/bin/env bash
# Sourced by start-mt5.sh, login-mt5.sh, install-ubuntu.sh and autotrade.sh: sets DISPLAY to a
# screen MT5 can draw on.
#
#   - DISPLAY already set and that screen exists: use it (a desktop session).
#   - Otherwise your desktop screen :0, if you are logged in to it.
#   - Otherwise it depends on the machine:
#       a PC (it starts a graphical login screen) waits for you to log in to the desktop, so MT5
#         always opens where you can see it: mt5_display returns 2 and nothing is started;
#       a VPS (no graphical login) uses a virtual screen from Xvfb, display :99 by default
#         (MT5_VIRTUAL_DISPLAY), started here if needed. Nobody sees it; MT5 works the same.
#         `autotrade.sh screen` shows it over VNC.
#   MT5_SCREEN=virtual forces the virtual screen, MT5_SCREEN=desktop forces waiting for the desktop.

_mt5_screen_exists() { [ -S "/tmp/.X11-unix/X${1#:}" ]; }

# A machine with a desktop: it boots to a graphical login screen, so a display manager (GDM,
# LightDM, SDDM...) is installed and enabled. Many cloud servers boot to graphical.target with no
# display manager at all: they are VPSs, with nobody to log in to a desktop.
mt5_has_desktop() {
  case "${MT5_SCREEN:-auto}" in
    virtual) return 1 ;;
    desktop) return 0 ;;
  esac
  [ "$(systemctl get-default 2>/dev/null)" = graphical.target ] || return 1
  [ -e "${MT5_DM_UNIT:-/etc/systemd/system/display-manager.service}" ] || systemctl is-enabled --quiet display-manager.service 2>/dev/null
}

# The desktop's access cookie. A service started before you logged in, or kept from an earlier
# login, does not have the current one (GNOME makes a new .mutter-Xwaylandauth.* file each login).
_mt5_desktop_auth() {
  [ -n "${XAUTHORITY:-}" ] && [ -f "$XAUTHORITY" ] && return 0
  local f
  f="$(ls -t "/run/user/$(id -u)"/.mutter-Xwaylandauth.* 2>/dev/null | head -n 1)"
  [ -z "$f" ] && [ -f "$HOME/.Xauthority" ] && f="$HOME/.Xauthority"
  if [ -n "$f" ]; then export XAUTHORITY="$f"; else unset XAUTHORITY; fi
}

mt5_display() {
  local d="${DISPLAY:-}"
  d="${d%%.*}"
  if [ "${MT5_SCREEN:-auto}" != virtual ]; then
    if [ -n "$d" ] && [ "$d" != "${MT5_VIRTUAL_DISPLAY:-:99}" ] && _mt5_screen_exists "$d"; then export DISPLAY="$d"; _mt5_desktop_auth; return 0; fi
    if _mt5_screen_exists ":0" && [ -O "/tmp/.X11-unix/X0" ]; then export DISPLAY=":0"; _mt5_desktop_auth; return 0; fi
    if mt5_has_desktop; then
      echo "Waiting for you to log in to the desktop: MT5 opens there, where you can see it." >&2
      return 2
    fi
  fi
  local v="${MT5_VIRTUAL_DISPLAY:-:99}"
  if ! _mt5_screen_exists "$v"; then
    command -v Xvfb >/dev/null || { echo "No screen for MT5 and Xvfb is not installed: run setup/install-ubuntu.sh (or sudo apt install xvfb)." >&2; return 1; }
    nohup Xvfb "$v" -screen 0 1280x1024x24 -nolisten tcp >/dev/null 2>&1 &
    for _ in 1 2 3 4 5 6 7 8 9 10; do _mt5_screen_exists "$v" && break; sleep 0.5; done
    _mt5_screen_exists "$v" || { echo "Xvfb did not start on $v." >&2; return 1; }
  fi
  export DISPLAY="$v"
}
