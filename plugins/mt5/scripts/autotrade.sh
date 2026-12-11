#!/usr/bin/env bash
# Unattended trading runner for the mt5 plugin.
#
# Every check_interval_minutes it starts Claude Code without a chat (claude -p) to run one
# /mt5:autotrade check: read the market and apply the strategy from the plugin's settings.
# It trades only when the plugin's allow_trading AND autonomous_mode settings are on, and the
# server's limits (max lots, orders a day, max daily loss, open positions, live accounts, stop
# loss) apply to every order. In those runs Claude has the mt5 tools and nothing else: no
# shell, no files, no web.
#
#   autotrade.sh run        the loop, in this terminal (Ctrl+C ends it)
#   autotrade.sh once       one check now, then exit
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

interval_minutes() {
  local m; m="$(setting check_interval_minutes 15)"
  [[ "$m" =~ ^[0-9]+$ ]] && (( m >= 1 && m <= 1440 )) || m=15
  echo "$m"
}

mt5_running() { pgrep -f 'MetaTrader 5.terminal64\.exe' >/dev/null; }

# One check. Returns at once (with a log line) when anything says not to trade.
check() {
  if [ -e "$STOP" ]; then log "STOP file present ($STOP): no check. 'mt5 resume' removes it."; return; fi
  if ! on "$(setting allow_trading false)"; then log "allow_trading is off in the mt5 plugin's settings: no check."; return; fi
  if ! on "$(setting autonomous_mode false)"; then log "autonomous_mode is off in the mt5 plugin's settings: no check."; return; fi
  if ! command -v claude >/dev/null; then log "claude is not on PATH: no check."; return; fi
  if ! mt5_running; then
    log "MT5 is not running: starting it."
    bash "$PLUGIN_ROOT/setup/start-mt5.sh" >>"$DIR/logs/$(date +%F).log" 2>&1
    case $? in
      0) ;;
      2) log "MT5 waits for your desktop login (this PC has a desktop): no check."; return ;;
      *) log "MT5 could not be started: no check."; return ;;
    esac
    sleep 90
  fi
  local prompt
  prompt="$(awk 'n>=2; /^---$/ {n++}' "$PLUGIN_ROOT/commands/autotrade.md")"
  log "check started"
  (
    flock -n 9 || { log "the previous check is still running: skipped."; exit 0; }
    cd "$DIR" && MT5_AUTONOMOUS_RUN=1 timeout 20m claude -p "$prompt" \
      --tools "" --allowedTools "mcp__plugin_mt5_mt5" --no-session-persistence \
      >>"$DIR/logs/$(date +%F).log" 2>&1
    log "check finished (exit $?)"
  ) 9>"$DIR/run.lock"
}

case "${1:-}" in
  run)
    log "runner started (every $(interval_minutes) min; settings from $SETTINGS)"
    while true; do
      check
      sleep "$(( $(interval_minutes) * 60 ))"
    done
    ;;
  once) check ;;
  stop) touch "$STOP"; log "STOP file created: no new orders and no checks until 'mt5 resume'." ;;
  resume) rm -f "$STOP"; log "STOP file removed." ;;
  install)
    # The service runs the "mt5" launcher, which follows the plugin when Claude Code updates it.
    bash "$PLUGIN_ROOT/scripts/mt5" link >/dev/null
    mkdir -p "$(dirname "$UNIT")"
    cat >"$UNIT" <<EOF
[Unit]
Description=MT5 unattended trading runner (Claude Code mt5 plugin)
After=graphical-session.target network-online.target

[Service]
ExecStart=$HOME/.local/bin/mt5 autotrade run
Environment=PATH=$(dirname "$(command -v claude)"):/usr/local/bin:/usr/bin:/bin
Restart=on-failure
RestartSec=60

[Install]
WantedBy=default.target
EOF
    systemctl --user daemon-reload && systemctl --user enable --now "$SERVICE" && echo "Installed and started: $SERVICE (log: $DIR/logs)."
    # Without "linger", user services stop when you log out or close SSH, and wait for a login after a reboot.
    if [ "$(loginctl show-user "$USER" -p Linger --value 2>/dev/null)" != yes ]; then
      loginctl enable-linger "$USER" 2>/dev/null || sudo loginctl enable-linger "$USER" || true
    fi
    if [ "$(loginctl show-user "$USER" -p Linger --value 2>/dev/null)" = yes ]; then
      echo "It keeps running after you log out or close SSH, and starts again after a reboot."
    else
      echo "WARNING: it stops when you log out. Run once: sudo loginctl enable-linger $USER"
    fi
    ;;
  uninstall)
    systemctl --user disable --now "$SERVICE" 2>/dev/null; rm -f "$UNIT"; systemctl --user daemon-reload; echo "Removed $SERVICE."
    ;;
  status)
    for s in allow_trading allow_live autonomous_mode check_interval_minutes max_daily_loss_percent max_open_positions max_volume max_orders_per_day; do
      printf '%-24s %s\n' "$s" "$(setting "$s" '(default)')"
    done
    printf '%-24s %s\n' strategy "$( [ -n "$(setting strategy '')" ] && echo set || echo 'NOT SET')"
    printf '%-24s %s\n' "STOP file" "$( [ -e "$STOP" ] && echo PRESENT || echo none)"
    printf '%-24s %s\n' service "$(systemctl --user is-active "$SERVICE" 2>/dev/null || true)"
    printf '%-24s %s\n' MT5 "$(mt5_running && echo running || echo 'not running')"
    echo "--- $DIR/logs/$(date +%F).log"; tail -n 20 "$DIR/logs/$(date +%F).log" 2>/dev/null
    ;;
  summary)
    days="${2:-1}"; [[ "$days" =~ ^[0-9]+$ ]] && (( days >= 1 && days <= 90 )) || days=1
    files=()
    for i in $(seq $((days - 1)) -1 0); do f="$DIR/logs/$(date -d "-$i day" +%F).log"; [ -f "$f" ] && files+=("$f"); done
    echo "period: last $days day(s), logs: ${#files[@]} file(s) in $DIR/logs"
    if [ ${#files[@]} -gt 0 ]; then
      echo "checks started:   $(cat "${files[@]}" | grep -c ' check started$')"
      echo "checks ok:        $(cat "${files[@]}" | grep -c 'check finished (exit 0)')"
      echo "checks failed:    $(cat "${files[@]}" | grep 'check finished (exit' | grep -vc '(exit 0)')"
      echo "last check:       $(cat "${files[@]}" | grep ' check started$' | tail -n 1 | cut -c1-19)"
      echo "skipped, by reason:"
      cat "${files[@]}" | grep -E 'no check\.|skipped' | cut -c21- | sort | uniq -c | sed 's/^/  /'
      echo "limits and errors met (count):"
      cat "${files[@]}" | grep -oE '\b(DAILY_LOSS_LIMIT|POSITION_LIMIT|DAILY_LIMIT|VOLUME_LIMIT|STOPPED|MARKET_CLOSED|NO_MONEY|OUTCOME_UNKNOWN|ORDER_REJECTED|MT5_NOT_CONNECTED|NOT_LOGGED_IN|AUTOTRADING_DISABLED|STRATEGY_UNREADABLE)\b' | sort | uniq -c | sed 's/^/  /'
      echo "claude errors (login, usage limit...):"
      cat "${files[@]}" | grep -iE 'not logged in|please run /login|usage limit|rate limit|authentication|invalid api key' | tail -n 3 | sed 's/^/  /'
    fi
    echo "STOP file:        $( [ -e "$STOP" ] && echo PRESENT || echo none)"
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
