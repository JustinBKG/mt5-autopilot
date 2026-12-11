---
description: Show open positions and pending orders on the MT5 account, with profit
---

Call the mt5 `get_account` tool, then `list_positions` and `list_orders`.

Head the answer with the account login and its environment (**LIVE** in capitals for a live account), balance and equity.

Then a table of positions: ticket, symbol, side, volume, open price, current price, stop loss, take profit, profit. Say plainly which positions have **no stop loss**. Give the total profit in the account currency.

Then pending orders, if any. Times are the broker's server time.

Call no tool that trades. If the user then wants to close or change a position, follow the trading-mt5-safely skill: preview, one line, an explicit yes.
