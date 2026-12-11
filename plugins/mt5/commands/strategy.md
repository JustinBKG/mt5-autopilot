---
description: Write a new trading strategy, or improve one of yours, with Claude, step by step
argument-hint: "[optional: your idea in a few words, or the id of a strategy to improve]"
---

Help the user write a strategy for their strategy library, which unattended runs follow (`/mt5:autotrade`). Their idea, or the strategy to improve, if they gave one: **$ARGUMENTS**

First call `list_strategies`. If the user named one of their strategies, or one clearly matches their idea, read it (`list_strategies` with `ids` and `include_text`) and offer to improve it rather than start over. Otherwise this is a new strategy.

## How to run the conversation

- Ask **one or two questions at a time**, in plain words, and suggest a sensible answer the user can accept. Never ask everything at once.
- The user decides the rules. You explain consequences and point out gaps; you do not push a strategy of your own. If they have no idea at all, offer two or three simple, well-known rule types to pick from (trend following with a moving average, breakout of the previous day's range, pullback in a trend), and say plainly that none is known to make money.
- Never promise or suggest profits.

## What the strategy must answer (ask until each is clear)

1. **Symbols**: check each with `list_symbols`, and write the broker's exact name (for example `EURUSDm` at Exness).
2. **Timeframe** for decisions (M15, H1, H4…). Decisions are made on **closed** candles only.
3. **Entry rules** for buys and for sells, precise enough that two people would decide the same on the same chart: indicators with their periods, which candle, which comparison. Prefer the indicators `get_indicators` computes exactly (sma, ema, rsi, atr, macd, bollinger, highest, lowest); others are judged from the candles and are less reliable.
4. **When not to trade**: hours or days (in broker server time), news, an open position already on the symbol.
5. **Stop loss**: where, in price or pips; every trade needs one.
6. **Exit**: take profit, moving the stop (break-even, trailing), closing on an opposite signal or at a time.
7. **Size**: risk per trade as a percentage of the balance (suggest 1% or less), minimum 0.01 lot.
8. **Limits of the strategy itself**: most trades a day, most open positions.
9. **No re-entry on the same signal**: each check starts from scratch and remembers nothing, so the rule must be checkable from the account, for example "no new trade on a symbol traded in the last 4 hours" (Claude sees it in `get_history`).
10. **Entry at a market price or with a pending order**: checks run one minute after each close of the strategy's timeframe candle, and nothing watches the market in between. For an exact entry price ("buy if it breaks 1.0900"), the rule should say to place a pending buy stop or limit order, which the broker fills between checks; say whether it expires.

Point out what the plugin's settings already enforce over the whole account, whatever the strategy says (`max_volume`, `max_orders_per_day`, `max_daily_loss_percent`, `max_open_positions`, required stop loss): call `trading_settings` and say the current values. The strategy's own limits (8) come on top: `max_positions`, `max_trades_per_day`, `risk_percent`.

If another **active** strategy already trades one of these symbols, say so: only one active strategy per symbol.

## Check it on recent prices

Before saving, take a **rough look** with `get_indicators` (the strategy's indicators, `last` up to 100) and `get_candles` for prices: how often would the entry rule have fired, and how would two or three of those trades have gone? Say clearly that this is a rough look, not a real backtest: it ignores spreads, slippage and many cases. If the rule never fires, or fires on almost every candle, say so and suggest a fix.

## Save it

Save it with `save_strategy`:
- `id`: short, lowercase, with dashes, from its name (for example `trend-eurusd`); keep the id when improving one.
- `name`, `symbols` (exact broker names), `timeframe`, `executor` `claude`, and `limits` from point 8.
- `text`: the rules, in the user's words wherever possible, in this shape:

```markdown
# Strategy: <short name>
Symbols: EURUSDm, XAUUSDm
Timeframe: H1, closed candles only

## Entry
- BUY when …
- SELL when …

## Do not trade
- …

## Stop loss and exit
- Stop loss: …
- Take profit: …
- …

## Size
- Risk 1% of the balance per trade at the stop loss, minimum 0.01 lot.
- At most … trades a day, … open positions.
```

Improving a strategy makes a new version and keeps the old one. If it is active, the new version applies from its next check: say so.

A new strategy is saved as a **draft**: it does not trade. Then tell the user the last steps, which only they do:
1. Try one check while watching: activate it, then `mt5 autotrade once` in a terminal, and read it with `mt5 status`.
2. Activate it: `mt5 strategy activate <id>`, or ask in `/mt5:strategies`. Unattended trading must be on: `/plugin` → **mt5** → **configure** → `unattended_trading`.
3. Start on a **demo** account and run it for days before anything else.

Never activate a strategy, turn settings on or start the runner yourself.
