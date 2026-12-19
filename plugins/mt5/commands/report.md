---
description: What happened on the MT5 account in the last days (default 1): trades, profit and loss, open positions, and how the unattended runner did
argument-hint: "[days, default 1]"
allowed-tools: Bash(bash ${CLAUDE_PLUGIN_ROOT}/scripts/mt5 summary:*), Bash(bash ${CLAUDE_PLUGIN_ROOT}/scripts/mt5 robots summary:*)
---

Report what happened on the user's MT5 account in the last **$ARGUMENTS** day(s) (1 if empty). Call no tool that trades.

1. **From MT5** (the real figures, from the broker):
   - `terminal_status` and `get_account`: account, **demo** or **LIVE**, balance, equity, connected or not.
   - `get_history` with `days` = the period: the closed trades (deals with `entry` "out" carry the result), and `by_strategy`: the result of each strategy (`manual` is trades placed by hand in a chat).
   - `list_strategies`: which strategies are active, finishing or paused now.
   - `list_positions` and `list_orders`: what is open now.
2. **From the runner**: run `bash ${CLAUDE_PLUGIN_ROOT}/scripts/mt5 summary <days>`. It gives the checks run, ok and failed, the last check time, skipped checks and why, limits and errors met, and the STOP file, service and MT5 state.
3. **From the robots**: run `bash ${CLAUDE_PLUGIN_ROOT}/scripts/mt5 robots summary <days>`. For each robot: whether MT5 has it loaded now, what it opened, closed and was refused (by the Guard's limits) in the period, how often it was loaded or removed, errors it printed, and `ATTENTION` lines.

Then answer in this shape, short, with numbers from the tools only (never estimate or invent one):

> **Last 3 days, demo account 5012345**
> - **Net result: +5.10 USD** (4 trades closed: 3 won +7.20 USD, 1 lost −2.10 USD; commissions and swaps included)
> - By strategy: trend-eurusd +6.30 USD (3 trades) · breakout-gold −1.20 USD (1 trade)
> - Balance 500.00 → 505.10 USD, equity 505.50 USD
> - Open now: 1 position, EURUSDm buy 0.01 (trend-eurusd), +0.40 USD, stop loss 1.08450
> - Runner: 72 checks, all ok, last 12 min ago. Limits met: none.
> - Robots: gold-robot loaded in MT5, opened 2 and closed 2 trades; refused once (DAILY_LOSS_LIMIT).

Leave out the runner or robots line when there is nothing of it (no checks in the period, no robot).

Then, only if there is any, a **Needs attention** line: every `ATTENTION` line of the robots summary, failed checks, a last check much older than the interval, MT5 not running or not connected, Claude login or usage-limit errors, the STOP file, a limit met (`DAILY_LOSS_LIMIT` and so on), positions without a stop loss. Say what fixes each.

If the user asks why a trade was or was not taken: for a Claude strategy, the runner's daily logs are in `~/.mt5-autotrade/logs/` (one file a day), with Claude's report of each check. A robot follows its code: explain from its rules and code (`list_strategies` with `ids` and `include_text`) and the prices then (`get_candles`, `get_indicators`); what it printed is in MT5's `MQL5/logs/` folder (UTF-16 files; on Linux under `~/.mt5/drive_c/Program Files/MetaTrader 5/`, on Windows under `%APPDATA%\MetaQuotes\Terminal\<id>\`).
