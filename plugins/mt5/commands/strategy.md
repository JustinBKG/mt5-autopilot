---
description: Write (or improve) your trading strategy with Claude, step by step, for unattended trading
argument-hint: "[optional: your idea in a few words]"
allowed-tools: Read(~/.mt5-autotrade/**), Write(~/.mt5-autotrade/strategy.md), Edit(~/.mt5-autotrade/strategy.md)
---

Help the user write the strategy that unattended runs follow (`/mt5:autotrade`). Their idea, if they gave one: **$ARGUMENTS**

The file is `~/.mt5-autotrade/strategy.md`. If it exists, read it first and offer to improve it rather than start over.

## How to run the conversation

- Ask **one or two questions at a time**, in plain words, and suggest a sensible answer the user can accept. Never ask everything at once.
- The user decides the rules. You explain consequences and point out gaps; you do not push a strategy of your own. If they have no idea at all, offer two or three simple, well-known rule types to pick from (trend following with a moving average, breakout of the previous day's range, pullback in a trend), and say plainly that none is known to make money.
- Never promise or suggest profits.

## What the strategy must answer (ask until each is clear)

1. **Symbols**: check each with `list_symbols`, and write the broker's exact name (for example `EURUSDm` at Exness).
2. **Timeframe** for decisions (M15, H1, H4…). Decisions are made on **closed** candles only.
3. **Entry rules** for buys and for sells, precise enough that two people would decide the same on the same chart: indicators with their periods, which candle, which comparison.
4. **When not to trade**: hours or days (in broker server time), news, an open position already on the symbol.
5. **Stop loss**: where, in price or pips; every trade needs one.
6. **Exit**: take profit, moving the stop (break-even, trailing), closing on an opposite signal or at a time.
7. **Size**: risk per trade as a percentage of the balance (suggest 1% or less), minimum 0.01 lot.
8. **Limits of the strategy itself**: most trades a day, most open positions.

Point out what the plugin's settings already enforce whatever the strategy says (`max_volume`, `max_orders_per_day`, `max_daily_loss_percent`, `max_open_positions`, required stop loss): call `trading_settings` and say the current values.

## Check it on recent prices

Before saving, take a **rough look** with `get_candles` (a few hundred candles of the strategy's timeframe on each symbol): how often would the entry rule have fired, and how would two or three of those trades have gone? Say clearly that this is a rough look, not a real backtest: it ignores spreads, slippage and many cases. If the rule never fires, or fires on almost every candle, say so and suggest a fix.

## Save it

Write `~/.mt5-autotrade/strategy.md` in this shape, in the user's words wherever possible:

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

Then tell the user the last steps, which only they do:
1. `/plugin` → **mt5** → **configure**: `strategy` = `~/.mt5-autotrade/strategy.md` (once; later edits of the file count at the next check), and `autonomous_mode` on when ready.
2. Try one check while watching: `mt5 autotrade once`, then read it with `mt5 status`.
3. Start on a **demo** account and run it for days before anything else.

Never turn settings on yourself and never start the runner.
