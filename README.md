# mt5-autopilot — MetaTrader 5 for Claude Code, with no third-party service

A Claude Code plugin for **your own** MetaTrader 5 terminal, through MetaQuotes' official
`MetaTrader5` Python package: read your account, positions, prices and history, trade with a
confirmation for every order, or let Claude trade **by your written strategy** while you are away.
Your broker password stays in MT5 on your machine; no service sits in between.

**Trading is off until you turn it on**, and then works within limits the server enforces in code:
demo accounts only unless you allow live, a maximum lot size, a daily order cap, an optional list of
symbols, a required stop loss, a maximum daily loss and a maximum number of open positions.

```
Claude Code ──stdio──▶ mt5_server.py (Windows Python, in Wine on Ubuntu) ──MetaTrader5──▶ MT5 terminal ──▶ broker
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
   /plugin marketplace add JustinBKG/agent-plugins
   /plugin install mt5@bonkoungou
   ```
2. **In Claude Code**: `/mt5:setup`. It checks the machine, adds the short `mt5` command to your
   terminal, and says what is missing.
3. **In a terminal**: `mt5 install`. It installs Wine, MT5, Windows Python and the MetaTrader5
   package (it asks your Linux password once for system packages; 5–10 minutes).
4. **In a terminal**: `mt5 login`. Type your account number, the **server exactly as your broker
   shows it** (e.g. `Exness-MT5Trial9`) and your password. MT5 logs in and turns on Algo Trading.
   It then restarts MT5 once and checks that MT5 logs in again by itself, as it must after every
   restart. On a VPS it does everything itself, even finding your broker's servers in a new MT5; on a
   PC, it tells you the clicks if one is needed. Type the password **only there**, never in a chat.
5. **In Claude Code**: `/mt5:status`. You see your account, demo or LIVE, and balance.
6. **To trade with Claude**: `/plugin` → **mt5** → **configure** → `allow_trading` on. Then ask, for
   example, *"buy 0.01 EURUSD with a 20 pip stop"*: Claude previews the order and asks you first.
7. **To let Claude trade while you are away**: see [Unattended trading](#unattended-trading).

## Quick start (Windows)

> New in 0.6.0. Start on a **demo** account, and please
> [report any problem](https://github.com/JustinBKG/mt5-autopilot/issues).

The same plugin, with the same commands, limits and unattended trading. You need 64-bit Windows,
[Claude Code](https://claude.com/claude-code) logged in, and
[Git for Windows](https://git-scm.com/downloads/win) (Claude Code uses it to ask you before each
trade; without it, trades are blocked).

1. Install the plugin as in step 1 above and restart Claude Code, then run `/mt5:setup`. It gives one
   PowerShell command, which installs MT5 (if there is none), the plugin's own Python and the `mt5`
   command (a few minutes).
2. **In a new terminal**: `mt5 login`. MT5 opens: log in there with "Save password" ticked. It then
   restarts MT5 and checks that it logs in again by itself.
3. Restart Claude Code and continue from step 5 above.

What differs from Ubuntu:
- MT5 and the runner start when you **log in to Windows**. After a restart, log in once (on a VPS,
  or set up automatic logon). On a VPS, close Remote Desktop without signing out.
- The computer must not sleep while trading: Settings > System > Power.
- `mt5 screen` is not needed: MT5 is on the computer's own screen.
- If you have several MT5 (one per broker), `mt5 login` asks which one Claude uses.

## Tools

| Tool | What it returns |
|---|---|
| `terminal_status` | MT5 running, connected, logged in; account demo / contest / live |
| `get_account` | Balance, equity, margin, free margin, margin level, leverage |
| `list_positions` | Open positions with stop loss, take profit and profit |
| `list_orders` | Pending orders |
| `get_quote` | Bid/ask, spread, lot sizes, whether the symbol trades |
| `get_candles` | OHLC candles (M1 … MN1, up to 1000) |
| `get_indicators` | Exact SMA, EMA, RSI, ATR, MACD, Bollinger bands, highest high, lowest low on closed candles, as MT5's charts show them |
| `get_history` | Closed deals of the last N days, with the net result, per strategy too |
| `list_symbols` | The broker's symbol names (e.g. `XAUUSD.m`) |
| `trading_settings` | The limits you set |
| `list_strategies` / `save_strategy` / `set_strategy_status` | Your strategy library: read it; write or change a strategy; activate, pause or retire one |
| `compile_robot` / `backtest_robot` | Robot strategies: compile the Expert Advisor with MetaEditor; backtest it in MT5's Strategy Tester |
| `preview_order` | Checks an order **without sending it**: margin, loss at stop loss, free margin after, blockers |
| `place_market_order` / `place_pending_order` | Open a trade (needs a `request_id`: a retry with the same id is never sent twice) |
| `close_position` / `modify_position` / `cancel_order` | Close (fully or partly), change stops, cancel a pending order |

Commands: `/mt5:setup`, `/mt5:status`, `/mt5:positions`, `/mt5:strategy` (write or improve a strategy with Claude), `/mt5:strategies` (your strategy library: activate, pause, switch, compare), `/mt5:robot` (turn a strategy into a robot, compile and backtest it), `/mt5:autotrade` (one check of your active strategies), `/mt5:report [days]`. Skill: `trading-mt5-safely`.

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
| `unattended_trading` | **off** | The master switch: on, your **active** strategies trade **without asking** (see below) |

Layers between a prompt and an order:
1. **The server's checks** (settings above, account demo/live, investor login, Algo Trading button,
   symbol trading hours, volume steps, stops on the right side and far enough), then MT5's own
   `order_check` before `order_send`.
2. **The confirmation hook**: Claude Code shows a one-line summary of each trade and asks you
   (except in an unattended run: `unattended_trading` on **and** started by the runner).
3. **The skill**: Claude previews each order and waits for your explicit yes (in an unattended run,
   it follows only your active strategies).

Orders you place through a chat carry magic number `26120401`; each strategy's orders carry its own number
(`26121001`, `26121002`…), so every trade is labelled with who placed it. Closes, stop changes and
cancels through a chat carry `26120402`.

## Unattended trading

Claude can trade by **your written strategies** while you are away. Nothing changes until you turn it on.

1. **Write a strategy with Claude**: `/mt5:strategy`. Claude asks you, a question or two at a time,
   for the symbols, timeframe, entry rules, stop loss, exits, size and the strategy's own limits,
   takes a rough look at recent prices, and saves it in your library as a **draft**.
2. **Activate it**: `mt5 strategy activate <id>`, or ask in `/mt5:strategies`.
3. **Settings**, under `/plugin` → **mt5** → **configure**: `allow_trading` and `unattended_trading` on,
   then `max_daily_loss_percent`, `max_open_positions` and the other limits. Turn on `allow_live` only
   if it may trade real money.
4. **Try one check while watching**: `mt5 autotrade once`, then `mt5 status` shows what Claude saw
   and decided.
5. **Keep it running**: `mt5 autotrade install`. It keeps running after you close SSH or log out,
   starts again after a reboot, starts MT5 again if needed, and follows plugin updates.
6. **Come back and ask**: **`/mt5:report 3`** gives the last 3 days: the net result from the broker,
   per strategy, trades won and lost, open positions, checks run and anything that needs attention.

**Stopping**, from gentlest to strongest. Open positions are never closed by any of these: they keep
their stop loss and take profit at the broker. To close them, ask Claude ("close all my positions").

| | What happens |
|---|---|
| Pause or retire one strategy (`mt5 strategy pause <id>`, `/mt5:strategies`) | It opens nothing new and manages its open trades until they close, then it is paused (a robot then leaves MT5 by itself) |
| `unattended_trading` off | No more Claude checks; robots leave MT5 at its next restart (the runner, within a minute). Nobody manages the open positions any more |
| `mt5 stop` (undo: `mt5 resume`) | At once: no new order from anyone, Claude or robot. Robots may still close and adjust their own trades |
| Algo Trading button off in MT5 | Robots can do nothing at all, and the plugin refuses every trade, even the ones you confirm |

`mt5 autotrade uninstall` removes the background service: no more Claude checks or supervision, but
robots already in MT5 keep trading while MT5 runs.

### Robots

A strategy can also be executed by a **robot**: an Expert Advisor that runs inside MT5 and costs no
Claude usage once written. `/mt5:robot` turns a strategy into one:

1. Claude writes the MQL5 code from your rules (they must be fully mechanical: Claude asks about
   anything left to judgment).
2. The plugin compiles it with MetaEditor; Claude fixes any errors.
3. The plugin backtests it in MT5's Strategy Tester over the period you choose (30 seconds to a few
   minutes), in a second copy of MT5 next to yours (`MetaTrader 5 Tester`, hard links: almost no
   disk space), so your MT5 keeps running. Results are kept per version.

Every robot trades only through the plugin's **Guard** (`server/robot/Guard.mqh`), compiled into it
with your limits: its strategy's symbols and magic number, `max_volume`, a stop loss, open
positions, trades a day, the daily loss limit, risk per trade, live accounts, and the emergency
stop (`mt5 stop` also stops robots). The plugin refuses to compile code that sends orders any other
way, loads DLLs or uses the network.

**Putting a robot to work:** once tested, activate it (`/mt5:strategies` or `mt5 strategy activate <id>`).
The exact version you backtested is frozen and run: a later compile never replaces a running robot.
MT5 restarts with the plugin's chart profile `ClaudeRobots`, one chart per active robot, and Algo
Trading on: the runner does it by itself within a minute, or run `mt5 robots apply` (about 2 minutes;
positions stay at the broker). Several robots run at once, on different symbols. `mt5 robots` shows
whether each is loaded and what it did today. Pausing lets a robot finish its open trades, then it
leaves MT5 at the next restart; with no robot left, MT5 opens your own profile again. Robots keep
the limits they were compiled with: after changing the plugin's limits, compile and backtest again
before activating (the plugin refuses otherwise). While robots run, MT5 shows the `ClaudeRobots`
profile, not your own charts.

### Several strategies

Your strategies live in `~/.mt5-autotrade/strategies/`, one folder each (`mt5 strategy list`).

| | |
|---|---|
| **Status** | `draft` (written, not trading) → `active` → `paused` or `retired`. Only active strategies open trades |
| **One per symbol** | Several strategies can be active at once, on different symbols. Two on the same symbol is refused |
| **Executor** | `claude` (checked after each of its candle closes) or `robot` (an Expert Advisor inside MT5: no Claude usage once written; `/mt5:robot`) |
| **Its own limits** | `max_positions`, `max_trades_per_day`, `risk_percent` per trade, inside the account-wide settings above |
| **Versions** | Changing the rules makes a new version and keeps the old ones |
| **Its own trades** | Each strategy manages only its own trades, never yours or another strategy's. Results per strategy in `/mt5:report` |

**Switching or pausing** a strategy lets it **finish** by default: it opens nothing new and keeps
managing its open trades by its rules until they close (status `finishing`). A strategy you activate
on the same symbol meanwhile opens trades there once those are closed. If you prefer, Claude closes
them at once (`/mt5:strategies`, each close confirmed).

How it works: one minute after each candle close of an active strategy's timeframe (H1: at 17:01,
18:01…; for H4 and D1 by your broker's clock, read from MT5), the runner starts `claude -p` with the
steps of `/mt5:autotrade` for every strategy due then: one check covers them all, and an H4 strategy
is only looked at every 4 hours. Strategies activated or changed while it runs count from their next
candle close. It sets `MT5_AUTONOMOUS_RUN=1`. That Claude talks to Anthropic's servers with
the Claude Code login of the machine, and to MT5 through the plugin on the machine; no terminal or
chat needs to be open. It sends the check's instructions, your strategies and what the MT5 tools
return (balance, positions, prices), never your broker password. Between checks nothing watches
the market: only the stop loss and take profit, held at your broker, act. Use pending orders in
the strategy for exact entry prices. In that run Claude has **only the mt5 tools**: no shell,
no files, no web, and it cannot change your strategies. The confirmation hook lets trades through
only when `unattended_trading` is on **and** the run came from the runner; `trading_settings` reports
this as `autonomous_run`. Every server limit still applies to every order. Logs:
`~/.mt5-autotrade/logs/`, one file a day.

Know before turning it on:
- The machine and its internet connection must stay up. The runner starts MT5 if it is not running;
  MT5 logs in by itself with the password `mt5 login` saved.
- Claude Code must stay logged in on that machine: if its login expires, checks fail and
  `/mt5:report` says so.
- **Each check uses your Claude usage**, market open or not (24 checks a day with H1 strategies, 96 with M15).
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
| `mt5 strategy list` / `show <id>` | Your strategies / one with its rules |
| `mt5 strategy activate` / `pause` / `retire <id>` | Change a strategy's status (an active one finishes its trades first) |
| `mt5 robots` / `mt5 robots apply` | Your active robots and whether MT5 runs them / restart MT5 with exactly them |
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
  Memory: at least 2 GB of RAM, or RAM plus swap; with less, Linux stops MT5 in the middle of its start.
  `mt5 install` offers to add swap when the VPS has too little. 4 GB of RAM is comfortable.
- `MT5_SCREEN=virtual` or `MT5_SCREEN=desktop` overrides the choice.

## Other AI agents

The plugin is made for Claude Code, but its server is a standard
[MCP](https://modelcontextprotocol.io) server, so other MCP clients (Claude Desktop, Cursor, VS Code,
Codex CLI, Gemini CLI…) can use its tools after `mt5 install` and `mt5 login`. Not tested with each
of them. Add a stdio server like this, in your client's own MCP settings format:

```json
{
  "mt5": {
    "command": "bash",
    "args": ["/path/to/mt5-autopilot/plugins/mt5/scripts/run-server"],
    "env": { "MT5_ALLOW_TRADING": "false" }
  }
}
```

The settings are environment variables there: `MT5_ALLOW_TRADING`, `MT5_ALLOW_LIVE`,
`MT5_MAX_VOLUME`, `MT5_MAX_ORDERS_PER_DAY`, `MT5_ALLOWED_SYMBOLS`, `MT5_REQUIRE_STOP_LOSS`,
`MT5_MAX_DAILY_LOSS_PERCENT`, `MT5_MAX_OPEN_POSITIONS` (same meanings as in
[Trading settings](#trading-settings)). The server enforces its limits and the emergency stop in any
client. What only Claude Code has: the `/mt5:` commands, the settings screen, the hook that asks your
yes before each trade (rely on your client's own tool approval instead), and unattended Claude
strategies. Robots need no AI at all once built.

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
| `/mcp` shows mt5 failed | Run `bash "$(mt5 where)/scripts/run-server"` in a terminal: it prints what is missing |
| `MT5_NOT_CONNECTED` (IPC timeout) | MT5 is closed, or a window inside MT5 waits for an answer (for example "Open an account"): `mt5 start`, or look with `mt5 screen` |
| `mt5 login` fails, or MT5 says "Invalid account" | It shows MT5's own message. "Invalid account": the password, the account number or the server is wrong; an account exists on one server only, so copy the server exactly from your broker's page |
| `mt5 login` says MT5 does not know the server | A new MT5 knows only MetaQuotes' servers. In MT5 (`mt5 screen` on a VPS): File > Open an Account, type your broker's name, "Find your company", then Cancel. Then `mt5 login` again |
| MT5 is logged out after a restart | `mt5 login` again: it ends by checking that MT5 logs in by itself after a restart |
| MT5 stops by itself while starting (VPS) | Too little memory: add swap (`mt5 install` offers it), or use a VPS with more RAM |
| `NOT_LOGGED_IN` | `mt5 login` |
| `NO_HISTORY` | The broker's prices begin after the period's start: backtest from the day the message gives |
| `BACKTEST_FAILED` | The message gives the tester's own reason. No saved account: `mt5 login`. History errors: try a shorter or more recent period |
| `SYMBOL_NOT_FOUND` | Use `list_symbols`: brokers often add suffixes (`EURUSDm`) |
| MT5 stays grey and does not answer | A background installer (Microsoft WebView2) can hang under Wine; close MT5, then `mt5 start` again |
| `mt5 install` fails | Run it again: it continues where it stopped. It installs Wine from WineHQ by itself (MT5 hangs on Ubuntu's older Wine) |
| `mt5: command not found` | Open a new terminal after `/mt5:setup`, or run `~/.local/bin/mt5` |

## Development

```bash
python3 -m unittest discover -s tests      # uses tests/fake/MetaTrader5.py, no MT5 needed
claude plugin validate . --strict
claude --plugin-dir ./plugins/mt5          # try without installing
/plugin marketplace add /path/to/mt5-autopilot      # install from a local copy (development only; users install mt5@bonkoungou)
```

## Roadmap

- **0.3**: unattended trading by a written strategy, daily loss and open-position limits, emergency
  stop, `/mt5:report`, `/mt5:strategy`, the `mt5` command, PC and VPS (Xvfb), login without clicking.
- **0.4**: exact indicators; a strategy library: several strategies at once (one per
  symbol), versions, their own limits, switching that lets open trades finish, results per strategy.
- **0.5**: robot strategies: `/mt5:robot` writes an Expert Advisor from your
  strategy, the plugin compiles and backtests it, and tested robots trade inside MT5 with no Claude
  usage, several at once.
- **0.5.1**: on a VPS whose boot target is graphical but has no display manager, MT5
  uses the virtual screen instead of waiting for a desktop login; the `mt5` command also finds the
  plugin in bcode's folder.
- **0.5.2**: `mt5 install` works without Wine's 32-bit part (common on a VPS):
  Windows Python comes from the PSF's 64-bit NuGet package, checked against a pinned hash; the
  `mt5` command runs the newest installed version right after an update.
- **0.5.3**: tested end to end on a fresh 1 GB Ubuntu 24.04 VPS. `mt5 install` takes
  Wine 11 from WineHQ (MT5 hangs on Ubuntu's Wine 9) and runs MT5's installer under a private Wine 10
  copy, deleted afterwards (the installer refuses Wine 11); it checks memory and disk and offers swap.
  Wine never waits on its hidden "install Mono" prompt. `mt5 login` finds the broker's servers in a
  new MT5 and, on a VPS, logs in through MT5's own window with "Save password", so MT5 logs in again
  after a restart; when it fails, it shows MT5's own reason. MT5 is closed properly (like File > Exit)
  instead of being killed when the plugin restarts it.
- **0.5.4**: after `mt5 login`, MT5 really logs in again by itself after a restart.
  MT5 kept the password but not which account to log in to at start: `mt5 login` now writes the
  account, the server and Algo Trading into MT5's settings, restarts MT5 and checks it.
- **0.5.5**: backtests work when Claude Code runs over SSH (a VPS): the plugin's
  server now uses MT5's screen, without which the tester copy stopped at once. A backtest shows its
  progress (starting, logged in, downloading history, testing), stops waiting as soon as the tester
  has stopped, and says why from the tester's own journal.
- **0.5.6**: `mt5 login` finds more brokers in a new MT5: it tries several forms of
  the name in the server (`ICMarketsSC-Demo`: "ICMarketsSC", "IC Markets SC", "IC Markets"...), and
  searches again when MT5 closes itself for an update during the search. Tested on 28 brokers'
  server names; found 24, among them Exness, IC Markets, Pepperstone, XM, HFM, FBS, RoboForex,
  Alpari, FxPro, Tickmill, Admirals, Octa, FTMO, Vantage, OANDA, Deriv, Darwinex and Eightcap. For
  the others (e.g. Ava, Axi, LiteFinance, InstaForex), it says how to search once by hand.
- **0.5.7**: a backtest shows about how long is left, from your earlier backtests
  and the download's progress. Before starting, it checks that the broker has prices for the period,
  and gives the first day available if not. `guard_refusals` and `robot_problems` count only this
  run, no longer the day's earlier ones. A test in which MT5 had no prices (often `real_ticks`) is
  now a failure with its reason, instead of a result with 0 trades that made the robot "tested".
- **0.5.8**: MT5 no longer restarts every night when robots run. MT5 starts a new
  journal at midnight, and the runner, reading only that one, thought the robots were not loaded.
- **0.5.9**: the background runner follows plugin updates by itself, within 5 minutes
  and between checks. A runner started by an older version needs one last
  `systemctl --user restart mt5-autotrade` (or a reboot).
- **0.6.0** (this version): Windows, without Wine, with the same commands, limits, robots and
  unattended trading as on Ubuntu. Nothing changes for Ubuntu users.
- **Later**: a daily message on your phone (for example Telegram); a warning when Claude Code's login
  expires; Claude Code on your PC driving MT5 on a VPS.
- Later: macOS.

## License

[MIT](LICENSE). The software is provided "as is", without warranty of any kind: see the License and
the risk warning above.
