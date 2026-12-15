#!/usr/bin/env bash
# Logs MT5 in to your trade account without clicking anything, so it works on a VPS with no
# screen. Run it yourself, in a terminal:
#
#   mt5 login      (or: bash plugins/mt5/setup/login-mt5.sh)
#
# It asks for the login, server and password here (the password is not shown, and this script
# never stores it). A fresh MT5 knows only MetaQuotes' servers: if it never reached yours, the
# broker is searched first (File > Open an Account), so MT5 learns its servers.
#   - Virtual screen (VPS): MT5's own Login window is filled in with "Save password" ticked
#     (setup/mt5-screen.py). The password goes from here straight into that window, never into a file.
#   - Desktop: MT5 starts with a start-up file holding the login (readable only by you, deleted as
#     soon as MT5 has read it).
# Then it writes the account, the server and Algo Trading into MT5's settings, restarts MT5 and
# checks that MT5 logs in again by itself, as it must after every restart.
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

mt5_dir="$(dirname "$terminal")"
# MT5's journal since a point: the newest file, from a byte offset.
# Sets mark_file and mark_offset: where MT5's journal ends now.
journal_mark() { mark_file="$(ls -t "$mt5_dir"/logs/*.log 2>/dev/null | head -n 1)"; mark_offset="$(stat -c %s "$mark_file" 2>/dev/null || echo 0)"; }
journal_since() {  # <file> <offset>: lines written after the mark (a new day's file: all of it)
  python3 -I - "$mt5_dir/logs" "$1" "$2" <<'PY'
import glob, os, sys
logs, mark, offset = sys.argv[1], sys.argv[2], int(sys.argv[3])
newest = max(glob.glob(os.path.join(logs, "*.log")), key=os.path.getmtime, default=None)
if newest:
    data = open(newest, "rb").read()
    if os.path.abspath(newest) == os.path.abspath(mark):
        data = data[offset - offset % 2:]
    print(data.decode("utf-16-le", "replace").replace("\r", "").lstrip("\ufeff"))
PY
}
# Has this MT5 ever reached this server? (Then it knows the server's address.)
server_known() {
  python3 -I - "$mt5_dir/logs" "$server" <<'PY'
import glob, os, sys
for f in glob.glob(os.path.join(sys.argv[1], "*.log")):
    text = open(f, "rb").read().decode("utf-16-le", "replace")
    if f"authorized on {sys.argv[2]}" in text or f"authorization on {sys.argv[2]}" in text:
        sys.exit(0)
sys.exit(1)
PY
}

# A fresh MT5 knows only MetaQuotes' servers and silently ignores a login on any other broker's.
# It learns a broker's servers from the search in File > Open an Account.
broker="${server%%-*}"
# shellcheck source=../scripts/display.sh
source "$HERE/../scripts/display.sh"
mt5_display || true
# On the virtual screen (a VPS), the plugin clicks in MT5 itself; on a desktop, you do.
on_virtual=""; [ "${DISPLAY:-}" = "${MT5_VIRTUAL_DISPLAY:-:99}" ] && on_virtual=1
if ! server_known; then
  if ! pgrep -f 'MetaTrader 5.terminal64\.exe' >/dev/null; then bash "$HERE/start-mt5.sh" >/dev/null; fi
  if [ -n "$on_virtual" ]; then
    echo "MT5 does not know $broker's servers yet: searching for your broker in MT5 (1 to 5 minutes)..."
    found=""
    for _ in 1 2 3; do
      python3 -I "$HERE/mt5-screen.py" find-broker "$DISPLAY" "$server" "$mt5_dir/Config/servers.dat" && { found=1; break; }
      [ $? -eq 3 ] || break  # 3: MT5 closed itself for an update: start it again and search again
      bash "$HERE/start-mt5.sh" >/dev/null
    done
    if [ -z "$found" ]; then
      echo "That search did not work. Do it yourself once: run \"mt5 screen\", and in MT5 click"
      echo "File > Open an Account, type your broker's name, click \"Find your company\", then Cancel."
      echo "Then run mt5 login again."
      exit 1
    fi
  else
    cat <<SEARCH
MT5 may not know $broker's servers yet. In MT5, on your screen:
  File > Open an Account, type "$broker" (or your broker's name), click "Find your company",
  wait for the list, then click Cancel.
SEARCH
    read -rp "Press Enter when done. " _
  fi
fi

read -rsp "Password (not shown): " password; echo
[ -n "$password" ] || { echo "No password given."; exit 1; }
[[ "$password" != *$'\n'* && "$password" != *$'\r'* ]] || { echo "The password cannot contain a line break."; exit 1; }

ini="$WINEPREFIX/drive_c/mt5-login.ini"
cleanup() { rm -f "$ini"; }
trap cleanup EXIT
umask 077
experts='[Experts]\r\nEnabled=1\r\nAllowLiveTrading=1\r\nAllowDllImport=0\r\nAccount=0\r\nProfile=0\r\n'
if [ -n "$on_virtual" ]; then
  # Only Algo Trading in the start-up file. The login goes through MT5's own Login window with
  # "Save password" ticked: a password in a start-up file is used once and never kept, so MT5
  # would come back logged out after every restart. The password is never written to a file.
  printf "$experts" >"$ini"
else
  printf "[Common]\r\nLogin=%s\r\nPassword=%s\r\nServer=%s\r\nKeepPrivate=1\r\nNewsEnable=0\r\n$experts" \
    "$login" "$password" "$server" >"$ini"
  unset password
fi

# What MT5 reports through the MetaTrader5 package: "<login> <server> <algo trading 0/1>", or nothing.
logged_in_as() {
  timeout 60 wine "$python_exe" -c "
import MetaTrader5 as m
if m.initialize(timeout=20000):
    a, t = m.account_info(), m.terminal_info()
    if a: print(a.login, a.server, int(bool(t.trade_allowed)))
" </dev/null 2>/dev/null | tr -d '\r' | tail -n 1
}

# MT5 started with a start-up file (/config:) saves the password ("Save password"), but not which
# account to log in to at start, nor Algo Trading: it never writes its own settings in that mode.
# So: close MT5 properly, write them into its settings (Config/common.ini), start it normally,
# and check that it logs in by itself, as it will after every restart.
set_common_ini() {
  python3 -I - "$mt5_dir/Config/common.ini" "$login" "$server" <<'PY'
import os, sys
path, login, server = sys.argv[1:]
want = {"Common": {"Login": login, "Server": server}, "Experts": {"Enabled": "1", "AllowLiveTrading": "1"}}
lines = open(path, "rb").read().decode("utf-16").replace("\r", "").rstrip("\n").split("\n") if os.path.exists(path) else []
out, section, done = [], None, set()
def finish(section):
    for key, value in want.get(section, {}).items():
        if (section, key) not in done:
            out.append(f"{key}={value}")
            done.add((section, key))
for line in lines:
    if line.startswith("[") and line.rstrip().endswith("]"):
        finish(section)
        section = line.strip()[1:-1]
    elif "=" in line and section in want and line.split("=", 1)[0] in want[section]:
        key = line.split("=", 1)[0]
        line = f"{key}={want[section][key]}"
        done.add((section, key))
    out.append(line)
finish(section)
for name in want:
    if any((name, k) not in done for k in want[name]):
        out.append(f"[{name}]")
        finish(name)
open(path, "wb").write(("\r\n".join(out) + "\r\n").encode("utf-16"))
PY
}
keep_login_and_check() {
  echo "Checking that MT5 logs in again by itself after a restart (about a minute)..."
  bash "$HERE/stop-mt5.sh"
  set_common_ini
  bash "$HERE/start-mt5.sh" >/dev/null
  for _ in $(seq 1 12); do
    sleep 10
    got="$(logged_in_as || true)"
    if [ "${got%% *}" = "$login" ]; then
      read -r _ _ algo <<<"$got"
      echo "It does: MT5 keeps the password itself and logs in again by itself after a restart."
      if [ "$algo" = 1 ]; then echo "Algo Trading: on."; else echo "Algo Trading is OFF: turn it on in MT5 (mt5 screen), or run mt5 login again."; fi
      cat <<NEXT

Next, in Claude Code (restart it first if it says SETUP_NEEDED):
  /mt5:status       your account, demo or LIVE, and balance
Then, to let Claude trade: /plugin -> mt5 -> configure -> allow_trading (each trade still asks you).
NEXT
      exit 0
    fi
  done
  echo "After a restart, MT5 did not log in by itself: it did not keep the password."
  if [ -n "$on_virtual" ]; then
    echo "Run \"mt5 screen\" and, in MT5's Login window, type your password, tick \"Save password\", OK."
  else
    echo "In MT5's Login window, type your password, tick \"Save password\", OK"
    echo "(no window: File > Login to Trade Account)."
  fi
  exit 1
}

journal_mark
for attempt in 1 2; do
  echo "Starting MT5 and logging in (attempt $attempt of 2, up to 2 minutes)..."
  bash "$HERE/stop-mt5.sh"
  bash "$HERE/start-mt5.sh" "/config:C:\\mt5-login.ini" >/dev/null
  if [ -n "$on_virtual" ] && ! printf '%s\n' "$password" | python3 -I "$HERE/mt5-screen.py" login "$DISPLAY" "$login" "$server"; then
    echo "Could not fill in MT5's Login window. Do it yourself once: run \"mt5 screen\", and in MT5 click"
    echo "File > Login to Trade Account, fill it in, tick \"Save password\", OK."
    exit 1
  fi
  for _ in $(seq 1 12); do
    sleep 10
    got="$(logged_in_as || true)"
    if [ "${got%% *}" = "$login" ]; then
      cleanup
      read -r _ got_server _ <<<"$got"
      echo "Logged in: account $login on $got_server."
      keep_login_and_check
    fi
    # MT5 already refused this login (wrong password, account or server): no point waiting.
    journal_since "$mark_file" "$mark_offset" | grep -F "'$login'" | grep -qi 'authorization.*failed' && break 2
  done
  echo "Not logged in yet (MT5 may have restarted itself for an update)."
done

cleanup
echo "MT5 did not log in to $login on $server."
# What MT5 itself said about this account since the first attempt.
said="$(journal_since "$mark_file" "$mark_offset" | grep -F "'$login'" | grep -i 'authoriz' | tail -n 1 | cut -f 5- || true)"
if [ -n "$said" ]; then
  echo "MT5 says: $said"
  case "$said" in
    *"Invalid account"*) echo "The password, the account number or the server is wrong (check all three on your broker's page)." ;;
  esac
  echo "To see MT5's screen: mt5 screen"
  exit 1
fi
if pgrep -f 'MetaTrader 5.terminal64\.exe' >/dev/null && ls "$mt5_dir"/logs/*.log >/dev/null 2>&1; then
  echo "MT5 runs but never tried to reach $server: it does not know that server. Check its exact"
  echo "name on your broker's page. If it is right, run \"mt5 screen\" and in MT5 click File > Open an"
  echo "Account, type your broker's name, click \"Find your company\", then Cancel; then mt5 login again."
  exit 1
fi
if ls "$mt5_dir"/logs/*.log >/dev/null 2>&1 && ! pgrep -f 'MetaTrader 5.terminal64\.exe' >/dev/null; then
  echo "MT5 stopped by itself. On a small server this is usually memory: \"free -h\" shows it."
  echo "Add swap (mt5 install offers it) or more memory, then mt5 login again."
  exit 1
fi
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
