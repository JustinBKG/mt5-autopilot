---
description: Show whether MT5 is running and connected, and the account (demo or LIVE), balance and margin
---

Call the mt5 `terminal_status` tool, then `get_account`.

Show, briefly:
- The terminal: connected to the broker or not, and whether algorithmic trading is allowed.
- The account: login, server and environment (write **LIVE** in capitals for a live account), then balance, equity, free margin and margin level, in the account currency.

Then the trading settings from `terminal_status`: whether trading is allowed, whether live accounts are, max lots, max orders a day, allowed symbols and whether a stop loss is required. If trading is off, say that the user turns it on under `/plugin` → mt5 → configure.

If a tool answers with an error, say what it means and what fixes it (for `MT5_LIBRARY_MISSING`, `MT5_NOT_CONNECTED` or `NOT_LOGGED_IN`, point to `/mt5:setup`). Call no tool that trades.
