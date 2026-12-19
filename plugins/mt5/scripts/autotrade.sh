#!/usr/bin/env bash
# Unattended trading runner for the mt5 plugin.
#
# One minute after each candle close of an ACTIVE Claude strategy (its timeframe), it starts Claude
# Code without a chat (claude -p) to run one /mt5:autotrade check for every strategy due then: one
# check covers them all. Strategies live in ~/.mt5-autotrade/strategies (mt5 strategy list).
# It trades only when the plugin's allow_trading AND unattended_trading are on, and the
# server's limits (max lots, orders a day, max daily loss, open positions, live accounts, stop
# loss) apply to every order. In those runs Claude has the mt5 tools and nothing else: no
# shell, no files, no web.
#
#   autotrade.sh run        the loop, in this terminal (Ctrl+C ends it)
#   autotrade.sh once       one check now of every active Claude strategy, then exit
#   autotrade.sh install    run the loop as a service: keeps running after you log out or close
#                           SSH, and starts again after a reboot
#   autotrade.sh uninstall  remove that service
#   autotrade.sh stop       emergency stop: create the STOP file. No new orders (the server
#                           refuses them) and no more checks until "resume"
#   autotrade.sh resume     remove the STOP file
#   autotrade.sh status     settings, service, STOP file and the end of today's log
#   autotrade.sh summary [days]  what the runner did in the last days (default 1), for /mt5:report
#   autotrade.sh screen     look at MT5's screen and click in it, over VNC (for a VPS)
#
# Folder: MT5_AUTOTRADE_DIR (default ~/.mt5-autotrade): logs/<date>.log, STOP, run.lock.
set -uo pipefail

PLUGIN_ROOT="$(realpath "$(dirname "${BASH_SOURCE[0]}")/..")"
DIR="${MT5_AUTOTRADE_DIR:-$HOME/.mt5-autotrade}"
STOP="$DIR/STOP"
SETTINGS="${CLAUDE_CONFIG_DIR:-$HOME/.claude}/settings.json"
SERVICE=mt5-autotrade.service
UNIT="$HOME/.config/systemd/user/$SERVICE"
mkdir -p "$DIR/logs"
# shellcheck source=display.sh
source "$PLUGIN_ROOT/scripts/display.sh"

log() { printf '%s %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*" | tee -a "$DIR/logs/$(date +%F).log"; }

# One of the mt5 plugin's settings, as Claude Code saved it (pluginConfigs["mt5@..."].options).
setting() {
  python3 -I - "$SETTINGS" "$1" "$2" <<'EOF'
import json, sys
path, name, default = sys.argv[1:]
try:
    configs = json.load(open(path)).get("pluginConfigs", {})
except (OSError, ValueError):
    configs = {}
for key, value in configs.items():
    if key.split("@")[0] == "mt5" and name in (value.get("options") or {}):
        v = value["options"][name]
        print(str(v).lower() if isinstance(v, bool) else v)
        break
else:
    print(default)
EOF
}

on() { case "${1,,}" in 1|true|yes|on) return 0 ;; *) return 1 ;; esac; }

STRATEGIES=(python3 -I "$PLUGIN_ROOT/scripts/strategies.py")
ROBOTS=(python3 -I "$PLUGIN_ROOT/scripts/robots.py")

mode_line() {
  if ! on "$(setting unattended_trading false)"; then
    echo "OFF: nothing trades on its own (trades you confirm in a chat still work)"
  elif "${STRATEGIES[@]}" active; then
    echo "ON: active Claude strategies are checked one minute after each of their candle closes"
  else
    echo "ON, but no Claude strategy is active (mt5 strategy list)"
  fi
}

# Checks run just after each candle close of a strategy's timeframe: with H1, at 17:01, 18:01... so
# the candle the strategy reads is final, and no check lands mid-candle. Candles close on the
# broker's clock: whole hours from UTC, which only matters over H1 (H4, D1), where broker_offset
# reads it from MT5's latest price time.
AFTER_CLOSE=60   # seconds after the close

# The broker's clock minus UTC, in seconds (0 if MT5 cannot tell now). Kept for a day.
broker_offset() {
  local cache="$DIR/broker-offset" off
  if [ -f "$cache" ] && [ -n "$(find "$cache" -mmin -1440 2>/dev/null)" ]; then cat "$cache"; return; fi
  off="$(WINEPREFIX="${MT5_WINEPREFIX:-$HOME/.mt5}" WINEDEBUG=-all WINEDLLOVERRIDES="mscoree,mshtml=${WINEDLLOVERRIDES:+;$WINEDLLOVERRIDES}" timeout 60 wine 'C:\Python312\python.exe' -c "
import MetaTrader5 as m, time
best = None
if m.initialize(timeout=15000):
    for s in m.symbols_get() or ():
        if s.visible:
            t = m.symbol_info_tick(s.name)
            if t and t.time and (best is None or t.time > best):
                best = t.time
if best:
    diff = best - time.time()
    hours = round(diff / 3600)
    if abs(diff - hours * 3600) < 300 and -12 <= hours <= 14:  # a fresh price: the offset is whole hours
        print(hours * 3600)
" </dev/null 2>/dev/null | tr -d '\r' | tail -n 1)"
  if [[ "$off" =~ ^-?[0-9]+$ ]]; then echo "$off" >"$cache"; echo "$off"
  elif [ -f "$cache" ]; then cat "$cache"
  else echo 0; fi
}

# The next check: "<seconds since 1970> <id,id...>" (the strategies due then), or nothing.
next_check() {
  local off=0
  "${STRATEGIES[@]}" needs-offset && off="$(broker_offset)"
  "${STRATEGIES[@]}" next "$off"
}

# Sleep until a time, a minute at a time, so a PC waking from sleep is not thrown off.
sleep_until() {
  local now
  while now="$(date +%s)"; (( now < $1 )); do sleep $(( $1 - now < 60 ? $1 - now : 60 )); done
}

# Robots (Expert Advisors) see the emergency stop as a file in MT5's common folder.
ROBOT_STOP="${MT5_WINEPREFIX:-$HOME/.mt5}/drive_c/users/$USER/AppData/Roaming/MetaQuotes/Terminal/Common/Files/ClaudeMT5/STOP"

mt5_running() { pgrep -f 'MetaTrader 5.terminal64\.exe' >/dev/null; }

version_of() { sed -n 's/.*"version": *"\([^"]*\)".*/\1/p' "$1/.claude-plugin/plugin.json" 2>/dev/null | head -n 1; }
VERSION="$(version_of "$PLUGIN_ROOT")"

# After a plugin update, the running loop is still the old version: go on as the new one, in the
# same process (the service sees no restart). The "mt5" launcher finds the newest installed copy.
follow_update() {
  local launcher="$HOME/.local/bin/mt5" root new
  [ -x "$launcher" ] || return 0
  root="$("$launcher" where 2>/dev/null)" || return 0
  new="$(version_of "$root")"
  [ -n "$new" ] && [ "$new" != "$VERSION" ] || return 0
  [ "$(printf '%s\n%s\n' "$VERSION" "$new" | sort -V | tail -n 1)" = "$new" ] || return 0
  bash -n "$root/scripts/autotrade.sh" 2>/dev/null || return 0  # still being installed: next time
  log "plugin updated from $VERSION to $new: the runner goes on with the new version."
  exec "$launcher" autotrade run
}

# The first reason a check would not run now, with its fix; nothing when everything is ready.
not_ready() {
  if [ -e "$STOP" ]; then echo "the emergency stop is on. Fix: mt5 resume"; return; fi
  on "$(setting allow_trading false)" || { echo "allow_trading is off. Fix: in Claude Code, /plugin -> mt5 -> configure -> allow_trading on"; return; }
  on "$(setting unattended_trading false)" || { echo "unattended_trading is off. Fix: in Claude Code, /plugin -> mt5 -> configure -> unattended_trading on"; return; }
  "${STRATEGIES[@]}" active || { echo "no Claude strategy is active (robots run anyway: mt5 robots). Fix: /mt5:strategy in Claude Code writes one, then mt5 strategy activate <id> (mt5 strategy list shows them)"; return; }
  command -v claude >/dev/null || { echo "the claude command is not found. Fix: install Claude Code (https://claude.com/claude-code) and log in once by running claude"; return; }
}

# One check of the strategies due (a comma list; empty: every active or finishing Claude strategy).
# With "show", Claude's report is printed here too (mt5 autotrade once), not only logged.
check() {
  local show="${1:-}" due="${2:-}" why rc today
  today="$DIR/logs/$(date +%F).log"
  why="$(not_ready)"
  if [ -n "$why" ]; then log "no check: $why"; return 1; fi
  if ! mt5_running; then
    log "MT5 is not running: starting it (about 90 seconds)."
    bash "$PLUGIN_ROOT/setup/start-mt5.sh" >>"$today" 2>&1
    case $? in
      0) ;;
      2) log "no check: this PC has a desktop and nobody is logged in to it yet; MT5 opens there after you log in."; return 1 ;;
      *) log "no check: MT5 could not be started. Fix: run mt5 start and read its message."; return 1 ;;
    esac
    sleep 90
  fi
  local prompt
  prompt="$(awk 'n>=2; /^---$/ {n++}' "$PLUGIN_ROOT/commands/autotrade.md")"
  prompt+=$'\n\n'"Strategies due at this check: ${due:-all active and finishing Claude strategies}"
  (
    flock -n 9 || { log "skipped: the previous check is still running."; exit 3; }
    log "check started (${due:-all strategies})"
    cd "$DIR" || exit 1
    if [ -n "$show" ]; then
      echo "Claude is checking the market by your strategy (1 to 3 minutes)..."
      MT5_AUTONOMOUS_RUN=1 timeout 20m claude -p "$prompt" --tools "" --allowedTools "mcp__plugin_mt5_mt5" \
        --no-session-persistence 2>&1 | tee -a "$today"
      rc=${PIPESTATUS[0]}
    else
      MT5_AUTONOMOUS_RUN=1 timeout 20m claude -p "$prompt" --tools "" --allowedTools "mcp__plugin_mt5_mt5" \
        --no-session-persistence >>"$today" 2>&1
      rc=$?
    fi
    log "check finished (exit $rc)"
    exit "$rc"
  ) 9>"$DIR/run.lock"
}

after_once() {
  case "$1" in
    0) cat <<'DONE'

Done: above is Claude's report of this check (it is also in the log: mt5 status).
Happy with what it saw and decided? Run "mt5 autotrade once" a few more times, then
"mt5 autotrade install" to keep it running. To change the rules: /mt5:strategy in Claude Code.
Your strategies: mt5 strategy list
DONE
      ;;
    1) echo "Nothing was checked: the line above says why and how to fix it." ;;
    3) ;;
    124) echo "The check took more than 20 minutes and was stopped. Run it again; if it repeats, ask Claude Code to read the log (mt5 status)." ;;
    *) cat <<FAILED

The check failed (exit $1). The lines above say why. Most often:
  - Claude Code is not logged in on this machine: run "claude" once and log in.
  - Your Claude usage limit is reached: it works again when the limit resets.
  - MT5 is not ready: in Claude Code, /mt5:status says what is missing.
FAILED
      ;;
  esac
}

case "${1:-}" in
  run)
    log "runner $VERSION started: a check $AFTER_CLOSE s after each candle close of the active Claude strategies"
    # Every minute it reads the library again, so strategies activated, paused or changed meanwhile
    # count from their next candle close, without restarting anything.
    target="" due="" idle="" watched=0 looked=0
    while true; do
      # Robots activated or paused since: restart MT5 with exactly the active ones.
      out="$("${ROBOTS[@]}" apply --if-changed 2>&1)" && [ -n "$out" ] && log "$out"
      # Every 5 minutes: robots that should run are running (MT5 started, robots loaded).
      if (( $(date +%s) - watched >= 300 )); then
        watched="$(date +%s)"
        out="$("${ROBOTS[@]}" watch 2>&1)" && [ -n "$out" ] && log "$out"
      fi
      now="$(date +%s)"
      if [ -n "$target" ] && (( now >= target )); then
        check "" "$due" || true
        target=""
        continue
      fi
      # Every 5 minutes, between checks: a newer version of the plugin takes over.
      if (( now - looked >= 300 )); then looked="$now"; follow_update; fi
      read -r at ids < <(next_check) || true
      if [ -z "${at:-}" ]; then
        [ -z "$idle" ] && { log "waiting: no Claude strategy is active (mt5 strategy list)"; echo none >"$DIR/next-check"; }
        idle=1 target=""
        sleep 60
        continue
      fi
      idle=""
      if [ "$at" != "$target" ] || [ "$ids" != "$due" ]; then
        date -d "@$at" "+%Y-%m-%d %H:%M:%S ($ids)" >"$DIR/next-check"
        log "next check at $(date -d "@$at" '+%H:%M'): $ids"
      fi
      target="$at" due="$ids"
      sleep $(( target - now < 60 ? (target - now > 0 ? target - now : 1) : 60 ))
    done
    ;;
  once) check show; after_once $? ;;
  stop)
    touch "$STOP"
    mkdir -p "$(dirname "$ROBOT_STOP")" 2>/dev/null && touch "$ROBOT_STOP"
    log "EMERGENCY STOP on: no new orders and no checks until 'mt5 resume'."
    cat <<'STOPPED'
Robots in MT5 open nothing new either; they still manage their open trades.
Open positions are NOT closed: they keep their stop loss and take profit at the broker.
To close them: ask Claude in Claude Code ("close all my positions"), or close them in MT5.
To undo the stop: mt5 resume
STOPPED
    ;;
  resume)
    rm -f "$STOP" "$ROBOT_STOP"
    log "Emergency stop removed."
    echo "Checks start again at the next interval (or now: mt5 autotrade once)."
    ;;
  install)
    why="$(not_ready)"
    # The service runs the "mt5" launcher, which follows the plugin when Claude Code updates it.
    bash "$PLUGIN_ROOT/scripts/mt5" link >/dev/null
    mkdir -p "$(dirname "$UNIT")"
    cat >"$UNIT" <<EOF
[Unit]
Description=MT5 unattended trading runner (Claude Code mt5 plugin)
After=graphical-session.target network-online.target

[Service]
ExecStart=$HOME/.local/bin/mt5 autotrade run
Environment=PATH=$(dirname "$(command -v claude 2>/dev/null || echo /usr/bin/claude)"):/usr/local/bin:/usr/bin:/bin
Restart=on-failure
RestartSec=60

[Install]
WantedBy=default.target
EOF
    systemctl --user daemon-reload && systemctl --user enable --now "$SERVICE" \
      && echo "Installed and started: a check one minute after each candle close of your active Claude strategies."
    read -r at ids < <(next_check) || true
    [ -n "${at:-}" ] && echo "First check at $(date -d "@$at" '+%H:%M'), for: $ids"
    # Without "linger", user services stop when you log out or close SSH, and wait for a login after a reboot.
    if [ "$(loginctl show-user "$USER" -p Linger --value 2>/dev/null)" != yes ]; then
      echo "Allowing it to run while you are logged out (this may ask your Linux password)..."
      loginctl enable-linger "$USER" 2>/dev/null || sudo loginctl enable-linger "$USER" || true
    fi
    if [ "$(loginctl show-user "$USER" -p Linger --value 2>/dev/null)" = yes ]; then
      echo "It keeps running after you log out or close SSH, and starts again after a reboot."
    else
      echo "WARNING: it stops when you log out. To fix it, run once: sudo loginctl enable-linger $USER"
    fi
    [ -n "$why" ] && echo "NOTE: no check will run yet, because $why"
    cat <<'NEXT'

Next:
  mt5 status       is it running, and what did the last check do
  /mt5:report 3    in Claude Code, in a few days: results from your broker
  mt5 stop         emergency stop (mt5 resume to undo)
NEXT
    ;;
  uninstall)
    systemctl --user disable --now "$SERVICE" 2>/dev/null; rm -f "$UNIT"; systemctl --user daemon-reload
    echo "Removed: no more checks. Open positions are not touched. To start again: mt5 autotrade install"
    ;;
  status)
    printf '%-24s %s\n' "UNATTENDED TRADING" "$(mode_line)"
    for s in allow_trading allow_live max_daily_loss_percent max_open_positions max_volume max_orders_per_day; do
      printf '%-24s %s\n' "$s" "$(setting "$s" '(default)')"
    done
    echo "--- strategies:"
    "${STRATEGIES[@]}" list | grep -v '^One active\|^$'
    echo "--- robots:"
    "${ROBOTS[@]}" | sed 's/^/  /' 
    printf '%-24s %s\n' "emergency stop" "$( [ -e "$STOP" ] && echo 'ON (mt5 resume)' || echo off)"
    printf '%-24s %s\n' service "$(systemctl --user is-active "$SERVICE" 2>/dev/null || true)"
    printf '%-24s %s\n' MT5 "$(mt5_running && echo running || echo 'not running')"
    systemctl --user is-active --quiet "$SERVICE" 2>/dev/null && printf '%-24s %s\n' "next check" "$(cat "$DIR/next-check" 2>/dev/null || echo unknown)"
    echo "--- today's log ($DIR/logs/$(date +%F).log), last lines:"
    tail -n 20 "$DIR/logs/$(date +%F).log" 2>/dev/null || echo "(empty)"
    why="$(not_ready)"
    echo "---"
    if [ -n "$why" ]; then
      echo "Next step: $why"
    elif ! systemctl --user is-active --quiet "$SERVICE" 2>/dev/null; then
      echo "Next step: everything is ready. Try one check: mt5 autotrade once. Then keep it running: mt5 autotrade install"
    elif ! mt5_running; then
      echo "Next step: MT5 is not running; the next check starts it (or now: mt5 start)."
    else
      echo "All set: your active strategies are checked one minute after each of their candle closes. Results: /mt5:report in Claude Code."
    fi
    ;;
  summary)
    days="${2:-1}"; [[ "$days" =~ ^[0-9]+$ ]] && (( days >= 1 && days <= 90 )) || days=1
    files=()
    for i in $(seq $((days - 1)) -1 0); do f="$DIR/logs/$(date -d "-$i day" +%F).log"; [ -f "$f" ] && files+=("$f"); done
    echo "period: last $days day(s), logs: ${#files[@]} file(s) in $DIR/logs"
    if [ ${#files[@]} -gt 0 ]; then
      echo "checks started:   $(cat "${files[@]}" | grep -c ' check started')"
      echo "checks ok:        $(cat "${files[@]}" | grep -c 'check finished (exit 0)')"
      echo "checks failed:    $(cat "${files[@]}" | grep 'check finished (exit' | grep -vc '(exit 0)')"
      echo "last check:       $(cat "${files[@]}" | grep ' check started' | tail -n 1 | cut -c1-19)"
      echo "skipped, by reason:"
      cat "${files[@]}" | grep -E 'no check|skipped' | cut -c21- | sort | uniq -c | sed 's/^/  /'
      echo "limits and errors met (count):"
      cat "${files[@]}" | grep -oE '\b(DAILY_LOSS_LIMIT|POSITION_LIMIT|DAILY_LIMIT|VOLUME_LIMIT|STOPPED|MARKET_CLOSED|NO_MONEY|OUTCOME_UNKNOWN|ORDER_REJECTED|MT5_NOT_CONNECTED|NOT_LOGGED_IN|AUTOTRADING_DISABLED|SYMBOL_BUSY|STRATEGY_[A-Z_]+|NOT_YOURS|ROBOT_NOT_LOADED)\b' | sort | uniq -c | sed 's/^/  /'
      echo "claude errors (login, usage limit...):"
      cat "${files[@]}" | grep -iE 'not logged in|please run /login|usage limit|rate limit|authentication|invalid api key' | tail -n 3 | sed 's/^/  /'
    fi
    echo "emergency stop:   $( [ -e "$STOP" ] && echo 'ON (mt5 resume)' || echo off)"
    echo "service:          $(systemctl --user is-active "$SERVICE" 2>/dev/null || true)"
    echo "MT5:              $(mt5_running && echo running || echo 'not running')"
    ;;
  screen)
    mt5_display; rc=$?
    [ $rc -eq 2 ] && { echo "This PC has a desktop: log in to it, and MT5 opens there."; exit 0; }
    [ $rc -eq 0 ] || exit 1
    if [ "$DISPLAY" != "${MT5_VIRTUAL_DISPLAY:-:99}" ]; then echo "MT5 is on this computer's own screen ($DISPLAY): look at the desktop."; exit 0; fi
    command -v x11vnc >/dev/null || { echo "x11vnc is not installed: sudo apt install x11vnc"; exit 1; }
    ip="$(hostname -I 2>/dev/null | awk '{print $1}')"
    cat <<EOF
MT5's virtual screen ($DISPLAY) is shared now, on this machine only (nobody on the internet can reach it).
On YOUR computer:
  1. In a terminal:   ssh -L 5900:localhost:5900 $USER@${ip:-<this-server-ip>}
  2. In a VNC viewer (Remmina, TigerVNC...): connect to  localhost:5900
Click what you need in MT5, then close the viewer: sharing stops by itself.
EOF
    x11vnc -display "$DISPLAY" -localhost -nopw -once -quiet
    ;;
  *) awk 'NR > 1 && /^#/ { sub(/^# ?/, ""); print; next } NR > 1 { exit }' "${BASH_SOURCE[0]}"; exit 2 ;;
esac
