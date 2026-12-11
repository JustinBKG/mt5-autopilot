#!/usr/bin/env python3
"""PreToolUse hook: every mt5 trading tool call is put to the user, whatever permission
mode Claude Code is in ("ask" forces the dialog, even in bypass mode), with one line
saying what it will do. The server enforces the limits; this makes sure a person sees
each trade before it goes. Anything unexpected still asks.

The one exception is an unattended run: the user turned on the plugin's autonomous_mode
setting (Claude Code gives it to plugin hooks as CLAUDE_PLUGIN_OPTION_AUTONOMOUS_MODE)
AND this Claude Code was started by the plugin's runner, scripts/autotrade.sh, which sets
MT5_AUTONOMOUS_RUN=1. Then the trade is allowed without a dialog, since nobody is there
to answer it; the server's limits still apply.

Runs with the system's Linux python3, standard library only.
"""
import json
import os
import re
import sys

TRADE_TOOL = re.compile(r"^mcp__(?:plugin_mt5_)?mt5__(place_market_order|place_pending_order|close_position|modify_position|cancel_order)$")


def level(args, name):
    if name not in args:
        return "unchanged"
    return "REMOVED" if args[name] is None else str(args[name])


def summary(tool, a):
    stops = f", stop loss {a.get('stop_loss', 'NONE')}" + (f", take profit {a['take_profit']}" if a.get("take_profit") is not None else "")
    if tool == "place_market_order":
        return f"{str(a.get('side', '?')).upper()} {a.get('volume')} lots {a.get('symbol')} at market{stops}"
    if tool == "place_pending_order":
        expiry = f", expires in {a['expires_in_hours']} h" if a.get("expires_in_hours") else ""
        return f"{str(a.get('side', '?')).upper()} {a.get('kind')} {a.get('volume')} lots {a.get('symbol')} at {a.get('price')}{stops}{expiry}"
    if tool == "close_position":
        part = f" ({a['volume']} lots)" if a.get("volume") is not None else " (all of it)"
        return f"CLOSE position {a.get('ticket')}{part}"
    if tool == "modify_position":
        return f"position {a.get('ticket')}: stop loss {level(a, 'stop_loss')}, take profit {level(a, 'take_profit')}"
    if tool == "cancel_order":
        return f"CANCEL pending order {a.get('ticket')}"
    return tool


def _on(raw):
    return str(raw or "").strip().lower() in ("1", "true", "yes", "on")


def unattended(env=os.environ):
    option = env.get("CLAUDE_PLUGIN_OPTION_AUTONOMOUS_MODE", env.get("CLAUDE_PLUGIN_OPTION_autonomous_mode"))
    return _on(option) and env.get("MT5_AUTONOMOUS_RUN") == "1"


def decide(event):
    match = TRADE_TOOL.match(str(event.get("tool_name", "")))
    if not match:
        return None
    args = event.get("tool_input") or {}
    if unattended():
        return {
            "permissionDecision": "allow",
            "permissionDecisionReason": f"MT5 unattended run (autonomous_mode on): {summary(match.group(1), args)}. The server's limits still apply.",
        }
    return {
        "permissionDecision": "ask",
        "permissionDecisionReason": f"MT5 trade: {summary(match.group(1), args)}. The server refuses it if your plugin settings do not allow it.",
    }


def main():
    try:
        decision = decide(json.load(sys.stdin))
    except Exception as err:  # fail safe: ask
        decision = {"permissionDecision": "ask", "permissionDecisionReason": f"MT5: this trade could not be summarised ({err}). Read the tool call before allowing it."}
    if decision:
        print(json.dumps({"hookSpecificOutput": dict(hookEventName="PreToolUse", **decision)}))


if __name__ == "__main__":
    main()
