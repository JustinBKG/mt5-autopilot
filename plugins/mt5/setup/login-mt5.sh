#!/usr/bin/env bash
# Logs MT5 in to your trade account without clicking anything, so it works on a VPS with no
# screen. Run it yourself, in a terminal:
#
#   mt5 login      (or: bash plugins/mt5/setup/login-mt5.sh)
#
# It asks for the login, server and password here (the password is not shown or stored by this
# script), writes them to MT5's start-up file (readable only by you), restarts MT5 with it, and
# deletes the file as soon as MT5 has read it. MT5 itself then keeps the password ("Save password")
# and logs in again by itself after a restart. It also turns on Algo Trading.
#
# Your password goes only to MT5, never to Claude: do not paste it into a Claude chat.
set -euo pipefail

HERE="$(dirname "${BASH_SOURCE[0]}")"
export WINEPREFIX="${MT5_WINEPREFIX:-$HOME/.mt5}" WINEDEBUG=-all WINEDLLOVERRIDES="mscoree,mshtml=${WINEDLLOVERRIDES:+;$WINEDLLOVERRIDES}"
terminal="$(find "$WINEPREFIX/drive_c" -maxdepth 4 -iname terminal64.exe -not -ipath '* Tester/*' 2>/dev/null | head -n 1)"
[ -n "$terminal" ] || { echo "MT5 is not installed yet. Run \"mt5 install\" first, then \"mt5 login\" again."; exit 1; }
python_exe='C:\Python312\python.exe'

cat <<INTRO
mt5 login: logs MT5 in to your trade account. You need, from your broker's page for the account:
the account number, the server name and the password. The password is not shown while you type,
and it goes only to MT5 (never to Claude). This restarts MT5 and takes up to 2 minutes.

INTRO
read -rp "Account number (login): " login
[[ "$login" =~ ^[0-9]{3,20}$ ]] || { echo "The login is the account number, digits only."; exit 1; }
echo "Server: copy it EXACTLY from your broker's page for this account, number included."
echo "  Demo servers usually say Demo or Trial (e.g. Exness-MT5Trial9); Real or Live means real money."
read -rp "Server: " server
[[ "$server" =~ ^[A-Za-z0-9._\ -]{3,64}$ ]] || { echo "That does not look like a server name."; exit 1; }
if [[ "${server,,}" =~ real|live ]]; then
  read -rp "\"$server\" looks like a REAL-MONEY server. Continue? [y/N] " yes
  [[ "${yes,,}" == y* ]] || { echo "Stopped. Run mt5 login again with the demo server."; exit 1; }
fi
read -rsp "Password (not shown): " password; echo
[ -n "$password" ] || { echo "No password given."; exit 1; }
[[ "$password" != *$'\n'* && "$password" != *$'\r'* ]] || { echo "The password cannot contain a line break."; exit 1; }

ini="$WINEPREFIX/drive_c/mt5-login.ini"
cleanup() { rm -f "$ini"; }
trap cleanup EXIT
umask 077
printf '[Common]\r\nLogin=%s\r\nPassword=%s\r\nServer=%s\r\nKeepPrivate=1\r\nNewsEnable=0\r\n[Experts]\r\nEnabled=1\r\nAllowLiveTrading=1\r\nAllowDllImport=0\r\nAccount=0\r\nProfile=0\r\n' \
  "$login" "$password" "$server" >"$ini"
unset password

stop_mt5() {
  pkill -f 'MetaTrader 5.terminal64\.exe' 2>/dev/null || true
  for _ in $(seq 1 20); do pgrep -f 'MetaTrader 5.terminal64\.exe' >/dev/null || return 0; sleep 1; done
  pkill -9 -f 'MetaTrader 5.terminal64\.exe' 2>/dev/null || true
}

# What MT5 reports through the MetaTrader5 package: "<login> <server> <algo trading 0/1>", or nothing.
logged_in_as() {
  timeout 60 wine "$python_exe" -c "
import MetaTrader5 as m
if m.initialize(timeout=20000):
    a, t = m.account_info(), m.terminal_info()
    if a: print(a.login, a.server, int(bool(t.trade_allowed)))
" </dev/null 2>/dev/null | tr -d '\r' | tail -n 1
}

for attempt in 1 2; do
  echo "Starting MT5 and logging in (attempt $attempt of 2, up to 2 minutes)..."
  stop_mt5
  bash "$HERE/start-mt5.sh" "/config:C:\\mt5-login.ini" >/dev/null
  for _ in $(seq 1 12); do
    sleep 10
    got="$(logged_in_as || true)"
    if [ "${got%% *}" = "$login" ]; then
      cleanup
      read -r _ got_server algo <<<"$got"
      echo "Logged in: account $login on $got_server."
      if [ "$algo" = 1 ]; then echo "Algo Trading: on."; else echo "Algo Trading is OFF: run mt5 login again, or turn it on in MT5 (mt5 screen)."; fi
      echo "The start-up file with your password has been deleted. MT5 keeps the login and logs in again by itself."
      cat <<NEXT

Next, in Claude Code (restart it first if it says SETUP_NEEDED):
  /mt5:status       your account, demo or LIVE, and balance
Then, to let Claude trade: /plugin -> mt5 -> configure -> allow_trading (each trade still asks you).
NEXT
      exit 0
    fi
  done
  echo "Not logged in yet (MT5 may have restarted itself for an update)."
done

cleanup
echo "MT5 did not log in to $login on $server."
# MT5 writes its journal (logs/) within seconds of starting: none means it never really started.
if ! ls "$(dirname "$terminal")"/logs/*.log >/dev/null 2>&1; then
  echo "MT5 itself did not start (it wrote no journal), so the login details were never tried."
  echo "Run \"mt5 install\" again: it repairs Wine and MT5. Then mt5 login again."
  exit 1
fi
echo "Most often the server is wrong: an account exists on ONE server only (Exness-MT5Trial9 is not"
echo "Exness-MT5Trial8 or Exness-MT5Real19). Copy it from your broker's page, then check the password."
echo "To see MT5's screen and its message: mt5 screen"
exit 1
