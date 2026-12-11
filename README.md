# mt5 — MetaTrader 5 in Claude Code, with no third-party service

A Claude Code plugin for **your own** MetaTrader 5 terminal, through MetaQuotes' official
`MetaTrader5` Python package: read your account, positions, prices and history, trade with a
confirmation for every order, or let Claude trade **by your written strategy** while you are away.
Your broker password stays in MT5 on your machine; no service sits in between.

**Trading is off until you turn it on**, and then works within limits the server enforces in code:
demo accounts only unless you allow live, a maximum lot size, a daily order cap, an optional list of
symbols, a required stop loss, a maximum daily loss and a maximum number of open positions.

```
Claude Code ──stdio──▶ mt5_server.py (Windows Python in Wine) ──MetaTrader5──▶ MT5 terminal ──▶ broker
```

> **Risk warning.** Trading leveraged products such as forex and CFDs can lose more money than you
> expect, quickly. Claude can misread a market or your strategy, and software can fail. This plugin
> gives no financial advice and promises no profit. Start on a **demo** account, keep the limits low,
> and use real money only if you accept losing it. You trade at your own risk (see the License).

## Quick start (Ubuntu PC or VPS, about 15 minutes)

You need Ubuntu, [Claude Code](https://claude.com/claude-code) logged in, and an MT5 account at
your broker (a **demo** account to start).

1. **In Claude Code**, install the plugin, then restart Claude Code:
   ```
   /plugin marketplace add JustinBKG/mt5-claude-plugin
   /plugin install mt5@mt5-local
   ```
2. **In Claude Code**: `/mt5:setup`. It checks the machine, adds the short `mt5` command to your
   terminal, and says what is missing.
3. **In a terminal**: `mt5 install`. It installs Wine, MT5, Windows Python and the MetaTrader5
   package (it asks your Linux password once for system packages; 5–10 minutes).
4. **In a terminal**: `mt5 login`. Type your account number, the **server exactly as your broker
   shows it** (e.g. `Exness-MT5Trial9`) and your password. MT5 logs in, keeps the password, and turns
   on Algo Trading. No clicking, no screen needed. Type the password **only there**, never in a chat.
5. **In Claude Code**: `/mt5:status`. You see your account, demo or LIVE, and balance.
6. **To trade with Claude**: `/plugin` → **mt5** → **configure** → `allow_trading` on. Then ask, for
   example, *"buy 0.01 EURUSD with a 20 pip stop"*: Claude previews the order and asks you first.
7. **To let Claude trade while you are away**: see [Unattended trading](#unattended-trading).

## Tools

| Tool | What it returns |
|---|---|
| `terminal_status` | MT5 running, connected, logged in; account demo / contest / live |
| `get_account` | Balance, equity, margin, free margin, margin level, leverage |
| `list_positions` | Open positions with stop loss, take profit and profit |
| `list_orders` | Pending orders |
| `get_quote` | Bid/ask, spread, lot sizes, whether the symbol trades |
| `get_candles` | OHLC candles (M1 … MN1, up to 1000) |
| `get_history` | Closed deals of the last N days, with the net result |
| `list_symbols` | The broker's symbol names (e.g. `XAUUSD.m`) |
| `trading_settings` | The limits you set |
| `preview_order` | Checks an order **without sending it**: margin, loss at stop loss, free margin after, blockers |
| `place_market_order` / `place_pending_order` | Open a trade (needs a `request_id`: a retry with the same id is never sent twice) |
| `close_position` / `modify_position` / `cancel_order` | Close (fully or partly), change stops, cancel a pending order |

Commands: `/mt5:setup`, `/mt5:status`, `/mt5:positions`, `/mt5:strategy` (write your strategy with Claude), `/mt5:autotrade` (one check by your strategy), `/mt5:report [days]`. Skill: `trading-mt5-safely`.

## Trading settings

Set them with `/plugin` → **mt5** → **configure**. The server reads them on every call and refuses what
they do not allow, whatever the prompt says.

| Setting | Default | What it does |
|---|---|---|
| `allow_trading` | **off** | Off: every trading tool is refused |
| `allow_live` | **off** | Off: trades on a live (real money) account are refused |
| `max_volume` | `0.10` | Largest order, in lots |
| `max_orders_per_day` | `10` | New orders per 24 hours (closing, stop changes and cancels do not count) |
| `allowed_symbols` | empty (any) | Comma-separated list, e.g. `EURUSD,XAUUSD` |
| `require_stop_loss` | **on** | Every new order needs a stop loss; a stop loss cannot be removed |
| `max_daily_loss_percent` | `5` | New orders refused once today's loss (closed + open trades, broker day) reaches this % of the day's starting balance |
| `max_open_positions` | `5` | No new order while this many positions are open |
| `autonomous_mode` | **off** | On: runs started by the runner trade by your strategy **without asking** (see below) |
| `strategy` | empty | The rules for unattended trading: the text, or the absolute path of a text file |
| `check_interval_minutes` | `15` | How often the runner starts a check |

Layers between a prompt and an order:
1. **The server's checks** (settings above, account demo/live, investor login, Algo Trading button,
   symbol trading hours, volume steps, stops on the right side and far enough), then MT5's own
   `order_check` before `order_send`.
2. **The confirmation hook**: Claude Code shows a one-line summary of each trade and asks you
   (except in an unattended run: `autonomous_mode` on **and** started by the runner).
3. **The skill**: Claude previews each order and waits for your explicit yes (in an unattended run,
   it follows only your strategy).

Orders the plugin opens carry magic number `26120401`; its closes, stop changes and cancels `26120402`.

## Unattended trading

Claude can trade by **your written strategy** while you are away. Nothing changes until you turn it on.

1. **Write the strategy with Claude**: `/mt5:strategy`. Claude asks you, a question or two at a time,
   for the symbols, timeframe, entry rules, stop loss, exits and size, takes a rough look at recent
   prices, and saves `~/.mt5-autotrade/strategy.md`.
2. **Settings**, under `/plugin` → **mt5** → **configure**: `strategy` = `~/.mt5-autotrade/strategy.md`,
   `allow_trading` and `autonomous_mode` on, then `check_interval_minutes`, `max_daily_loss_percent`,
   `max_open_positions` and the other limits. Turn on `allow_live` only if it may trade real money.
3. **Try one check while watching**: `mt5 autotrade once`, then `mt5 status` shows what Claude saw
   and decided.
4. **Keep it running**: `mt5 autotrade install`. It keeps running after you close SSH or log out,
   starts again after a reboot, starts MT5 again if needed, and follows plugin updates.
5. **Come back and ask**: **`/mt5:report 3`** gives the last 3 days: the net result from the broker,
   trades won and lost, open positions, checks run and anything that needs attention.

**Emergency stop:** `mt5 stop`. The server refuses every new order and the runner makes no more checks,
until `mt5 resume`. The Algo Trading button in MT5 also stops all trading at once.
`mt5 autotrade uninstall` removes the background service.

How it works: every `check_interval_minutes`, the runner starts `claude -p` with the steps of
`/mt5:autotrade` and `MT5_AUTONOMOUS_RUN=1`. In that run Claude has **only the mt5 tools**: no shell,
no files, no web. The confirmation hook lets trades through only when `autonomous_mode` is on **and**
the run came from the runner; `trading_settings` reports this as `autonomous_run`. Every server limit
still applies to every order. Logs: `~/.mt5-autotrade/logs/`, one file a day.

Know before turning it on:
- The machine and its internet connection must stay up. The runner starts MT5 if it is not running;
  MT5 logs in by itself with the password `mt5 login` saved.
- Claude Code must stay logged in on that machine: if its login expires, checks fail and
  `/mt5:report` says so.
- **Each check uses your Claude usage**, market open or not (24 checks a day at 60 minutes, 96 at 15).
- Claude decides from your strategy text and the prices it reads; it can misjudge. Test on a demo
  account first, for days, and keep `max_daily_loss_percent` and `max_volume` low.

## The `mt5` command

`/mt5:setup` puts it in `~/.local/bin` (or run `bash <plugin folder>/scripts/mt5 link`).

| Command | What it does |
|---|---|
| `mt5 install` | Wine, MT5, Windows Python and the MetaTrader5 package (once) |
| `mt5 login` | Log MT5 in to your account, no clicking, works without a screen |
| `mt5 start` | Open MT5 |
| `mt5 screen` | Look at MT5's screen on a VPS, over VNC through an SSH tunnel |
| `mt5 autotrade once` / `install` / `uninstall` | One check now / keep checking / stop the service |
| `mt5 stop` / `mt5 resume` | Emergency stop / undo it |
| `mt5 status` / `mt5 summary [days]` | Settings, service, MT5 and the log / what the runner did |

## PC or VPS

The same steps work on both:
- **PC (boots to a graphical login):** MT5 always opens on your desktop, where you see it. If the runner
  starts before you log in (after a reboot), it waits for your desktop login. Turn off automatic
  suspend while trading: a sleeping PC runs nothing.
- **VPS (no graphical login):** MT5 runs on a virtual screen (Xvfb) that nobody sees. Log Claude Code in
  once on the VPS (run `claude`). To look at MT5's screen: `mt5 screen`, then follow the two lines it
  prints (an SSH tunnel and a VNC viewer on `localhost:5900`). The screen is shared on the VPS only,
  never on the internet.
- `MT5_SCREEN=virtual` or `MT5_SCREEN=desktop` overrides the choice.

## Environment variables

| Variable | Default | Meaning |
|---|---|---|
| `MT5_WINEPREFIX` | `~/.mt5` | Wine prefix holding MT5 and Python |
| `MT5_PYTHON` | `C:\Python312\python.exe` | Windows path of the Python to use |
| `MT5_TERMINAL_PATH` | (auto) | Windows path of `terminal64.exe`, if the package cannot find it |
| `MT5_AUTOTRADE_DIR` | `~/.mt5-autotrade` | The runner's folder: strategy, logs, STOP file |
| `MT5_SCREEN` | `auto` | `virtual` or `desktop` to force where MT5 opens |

## Troubleshooting

| Symptom | Fix |
|---|---|
| `/mcp` shows mt5 failed | Run `bash "$(mt5 where)/scripts/run-server.sh"` in a terminal: it prints what is missing |
| `MT5_NOT_CONNECTED` (IPC timeout) | MT5 is closed, or a window inside MT5 waits for an answer (for example "Open an account"): `mt5 start`, or look with `mt5 screen` |
| `mt5 login` fails, or MT5 says "Invalid account" | The server name is wrong in most cases: an account exists on one server only. Copy it exactly from your broker's page |
| `NOT_LOGGED_IN` | `mt5 login` |
| `SYMBOL_NOT_FOUND` | Use `list_symbols`: brokers often add suffixes (`EURUSDm`) |
| MT5 stays grey and does not answer | A background installer (Microsoft WebView2) can hang under Wine; close MT5, then `mt5 start` again |
| The MT5 or Python installer fails under Wine | Install WineHQ stable instead of Ubuntu's Wine, and run `mt5 install` again |
| `mt5: command not found` | Open a new terminal after `/mt5:setup`, or run `~/.local/bin/mt5` |

## Development

```bash
python3 -m unittest discover -s tests      # uses tests/fake/MetaTrader5.py, no MT5 needed
claude plugin validate . --strict
claude --plugin-dir ./plugins/mt5          # try without installing
/plugin marketplace add ~/webApps/mt5-claude-plugin   # install from this folder
```

## Roadmap

- **0.3** (this version): unattended trading by a written strategy, daily loss and open-position
  limits, emergency stop, `/mt5:report`, `/mt5:strategy`, the `mt5` command, PC and VPS (Xvfb),
  login without clicking.
- **0.4**: a daily message on your phone (for example Telegram); a warning when Claude Code's login
  expires; Claude Code on your PC driving MT5 on a VPS.
- Later: Windows (MT5 without Wine) and macOS.

## License

[MIT](LICENSE). The software is provided "as is", without warranty of any kind: see the License and
the risk warning above.
