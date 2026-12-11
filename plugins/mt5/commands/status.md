---
description: Show whether MT5 is running and connected, and the account (demo or LIVE), balance and margin
---

Call the mt5 `terminal_status` tool, then `get_account`.

Show, briefly:
- The terminal: connected to the broker or not, and whether Algo Trading is on.
- The account: login, server and environment (write **LIVE** in capitals for a live account), then balance, equity, free margin and margin level, in the account currency.
- The settings from `terminal_status`: whether trading is allowed, live accounts, max lots, max orders a day, max daily loss, max open positions, required stop loss, and whether `unattended_trading` is on. Then `list_strategies`: the active and finishing strategies, one line each (id, symbols, timeframe, open positions).

End with **one next step**, the first that applies:
- Algo Trading off: click the Algo Trading button in MT5 (green), or run `mt5 login` in a terminal.
- Trading off: if they want Claude to trade, `/plugin` → mt5 → configure → `allow_trading`, then restart Claude Code (each trade still asks them).
- Otherwise: what they can do now (ask for prices or positions, place a trade, `/mt5:strategy` to write a strategy, `/mt5:strategies` to manage them).

If a tool answers with an error instead, the message says what is missing and the user's next step: pass it on in plain words, as that one next step, and suggest `/mt5:setup` for the full checklist. Call no tool that trades. Never ask for the broker password.
