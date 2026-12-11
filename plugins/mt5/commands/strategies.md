---
description: Your strategy library - see, compare, activate, pause, switch or retire strategies
argument-hint: "[optional: what to do, for example \"switch EURUSD to breakout-eur\"]"
---

Manage the user's strategy library. Their request, if they gave one: **$ARGUMENTS**

1. Call `list_strategies`, `get_history` (days 30) and `trading_settings`. Show a short table: id, name, status, executor (claude or robot), symbols, timeframe, version, open positions, and its results over 30 days from `get_history`'s `by_strategy` (net, trades won and lost). Say whether `unattended_trading` is on: without it, nothing trades on its own even when active.
2. Explain the statuses in one line when useful: **draft** (written, not trading), **tested** (a robot with a backtest of its current code), **active** (trades), **finishing** (opens nothing new and manages its open trades until they are closed, then takes its next status), **paused**, **retired**.
3. Then do what the user asks, always **after** saying what will happen and getting their yes:
   - **Activate** (`set_strategy_status` active): one active strategy per symbol. If another active one has the same symbol, propose to switch (below). A **robot** strategy must be **tested** first (`/mt5:robot`): the version backtested is the one put to work, and a robot compiled before the plugin's limits changed must be compiled and backtested again (`LIMITS_CHANGED`). MT5 restarts by itself with the change within a minute when the runner is installed (`mt5 autotrade install`); otherwise the user runs `mt5 robots apply` in a terminal (about 2 minutes; positions stay at the broker meanwhile). `mt5 robots` shows whether MT5 runs them. Robots also need `unattended_trading` on, and turning on Algo Trading in MT5 is part of starting them.
   - **Pause or retire**: the strategy finishes by default: it opens nothing new and keeps managing its open trades by its rules until they close. If the user prefers, close its positions now with `close_position` and cancel its orders with `cancel_order` (each one confirmed), as the `trading-mt5-safely` skill says.
   - **Switch** a symbol from strategy A to B: pause A, then activate B. By default A **finishes** its open trades; B opens new trades on that symbol only once they are closed (until then the server answers `SYMBOL_BUSY`). Offer the other choice: close A's trades now, then B starts at once.
   - **Change** a strategy's rules, symbols, timeframe or limits: use `/mt5:strategy <id>` (a new version; the old one is kept).
   - **Compare** strategies or versions: by results in `get_history`'s `by_strategy`, and by their rules (`list_strategies` with `include_text`). Few trades say little: say so.
4. End with the one next step that applies (for example: turn on `unattended_trading`, `mt5 autotrade once` to watch a check, or `mt5 autotrade install` to keep it running).

Change the library only for what the user asked and confirmed. Never ask for the broker password.
