---
description: Turn a strategy into a robot (an Expert Advisor that trades inside MT5 with no Claude usage), compile it and backtest it
argument-hint: "[strategy id, or your idea]"
---

Build a **robot** for the user: an MQL5 Expert Advisor that follows one of their strategies inside MT5, compiled and backtested by the plugin. Their request: **$ARGUMENTS**

## 1. The strategy

Call `list_strategies` (with `include_text`).
- A strategy with executor `robot` that they named (for example just written with `/mt5:strategy`): build or improve its robot.
- A Claude strategy they want as a robot: create a **new** strategy with `save_strategy`, the same rules, symbols, timeframe and limits, executor `robot`, and an id ending in `-robot` (the Claude one stays as it is). Ask first.
- No strategy yet: write one with them first, as `/mt5:strategy` does, with executor `robot`.

A robot follows its rules **exactly**, so the rules must be fully mechanical: every indicator with its period, which candle, which comparison, the stop loss and the size as numbers. Anything left to judgment ("when the trend looks strong", "avoid news") must become a precise rule or be dropped: ask the user which.

## 2. Write the code

One MQL5 Expert Advisor with `OnInit`, `OnTick` (and `OnDeinit` if it frees handles). The plugin puts the limits and the **Guard** in front of your code, so:

- **Trade only through the Guard's functions.** The plugin refuses code that uses `OrderSend`, `CTrade`, `#include <Trade/...>`, `#import`, network functions, `FILE_COMMON`, `#define CLAUDE_...` or functions ending in `_`.
- Prices for `sl`, `tp` and pending orders are **prices**, not points. Every new order needs a stop loss (unless the user turned `require_stop_loss` off).
- Decide on **closed** candles: call `ClaudeNewBar(_Symbol, CLAUDE_TIMEFRAME)` first in `OnTick` (required: it also tells the plugin when a paused robot has finished its trades) and return when it is false; read indicators at shift 1 (the candle that just closed) with `iMA`, `iRSI`, `iATR`, `iMACD`, `iBands`… and `CopyBuffer`.
- Manage before you add: first apply exits to its own positions, then look for entries.
- Keep the strategy's numbers as `input` variables, so a backtest shows what was used.

What the Guard gives you:

| | |
|---|---|
| `ClaudeBuy(symbol, volume, sl, tp=0, comment="")`, `ClaudeSell(...)` | Market orders. `false` when refused or rejected |
| `ClaudeBuyLimit(symbol, volume, price, sl, tp=0, expiration=0, comment="")`, `ClaudeSellLimit`, `ClaudeBuyStop`, `ClaudeSellStop` | Pending orders |
| `ClaudeClose(ticket, volume=0)`, `ClaudeModify(ticket, sl, tp)`, `ClaudeCancel(ticket)` | Its own trades only; always allowed, even when stopped |
| `ClaudeOwnPositions(ulong &tickets[], symbol="")`, `ClaudeOwnOrders(...)`, `ClaudePositionsCount(symbol="")` | Its own positions and pending orders (by its magic number) |
| `ClaudeCanOpen()` | Whether anything new may be opened now |
| `ClaudeNewBar(symbol, timeframe)` | True once per new candle |
| `ClaudeLastRefusal` | Why the last call refused, for example `VOLUME_LIMIT: ...` |
| `CLAUDE_TIMEFRAME`, `CLAUDE_SYMBOLS`, `CLAUDE_STRATEGY`, `CLAUDE_MAGIC` | The strategy's timeframe (`PERIOD_H1`…), symbols (`"EURUSDm,XAUUSDm"`), id and magic number |

The Guard refuses, whatever the code asks: symbols outside the strategy, more than `max_volume`, no stop loss, stops on the wrong side, too many positions (account and strategy), too many trades a day, past the daily loss limit, risk over the strategy's `risk_percent`, a live account without `allow_live`, the emergency stop (`mt5 stop`) and a finishing strategy. **Never size around a limit**: if the strategy's size would be over a limit, tell the user.

Sizing by risk: compute the volume from the stop distance with `OrderCalcProfit` (or tick value), round **down** to `SYMBOL_VOLUME_STEP`, and skip the trade if it is under `SYMBOL_VOLUME_MIN`.

## 3. Compile

Call `compile_robot` with the whole code. On errors, fix them (the line numbers are your code's) and compile again, up to 5 times; then show the user the remaining errors. An error marked as in the plugin's header or Guard is a plugin bug: tell the user.

## 4. Backtest

Ask the user the period (suggest the last 6 to 12 months) and the deposit (suggest their balance), then call `backtest_robot`. It takes 30 seconds to a few minutes; the first run on a symbol also downloads its price history. After a first backtest with the same `model`, the progress also shows the time left. `NO_HISTORY` means the broker's prices begin later than the period: propose the day it gives.

Report plainly, in the account currency: net profit, profit factor, max drawdown, number of trades, win rate, and what the Guard refused (`guard_refusals`: for example `VOLUME_LIMIT` means the strategy's size is over `max_volume`). Then say what it means, honestly:
- Under about 30 trades: too few to say anything.
- A profit factor under 1 loses money; a deep drawdown can wipe an account even when the end result is positive.
- A backtest is the past with the tester's spread and fills. It does not predict results.
- Tweaking the rules until the past looks good (overfitting) usually fails on new prices: suggest checking a second, separate period instead.
- `history_note`, when present, means part of the period had no prices: say which days were really tested.
- `robot_problems` lists errors the robot printed: fix the code.

Compare with earlier versions when there are any (`list_strategies` with `ids`: `backtests`).

## 5. After

The first backtest of the current robot makes the strategy **tested**. Changing the rules or the code makes it a draft again, until it is compiled and backtested again.

To put it to work, the user activates it (in `/mt5:strategies`, or `mt5 strategy activate <id>`). MT5 restarts by itself with the change within a minute when the runner is installed (`mt5 autotrade install`); otherwise the user runs `mt5 robots apply` in a terminal (about 2 minutes; positions stay at the broker meanwhile). `mt5 robots` shows whether MT5 runs them. It then trades inside MT5 by itself, with no Claude usage, while `unattended_trading` is on; `mt5 stop` stops it from opening trades. Never activate a strategy, change settings or trade from this command.
