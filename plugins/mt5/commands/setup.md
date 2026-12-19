---
description: Check the whole MT5 setup (install, login, trading, unattended trading) and say the one next step
allowed-tools: Bash(ls:*), Bash(find:*), Bash(wine --version), Bash(command -v:*), Bash(bash ${CLAUDE_PLUGIN_ROOT}/scripts/mt5 link), Bash(bash ${CLAUDE_PLUGIN_ROOT}/scripts/mt5 status)
---

**On Windows** (no WSL), skip the checks and the table below. Call `terminal_status`: its message gives the next step. If the mt5 tools are not there at all, the next step is, in PowerShell: `powershell -ExecutionPolicy Bypass -File "${CLAUDE_PLUGIN_ROOT}\setup\install-windows.ps1"`, then log in to MT5 and restart Claude Code. Trading from Claude also needs Git for Windows (https://git-scm.com/downloads/win), which runs the question before each trade. Unattended trading is not available on Windows yet. Answer with the same kind of checklist.

Check where the user is in the setup, without installing or changing anything except step 1, and tell them **the one next step**.

## Checks, in order

1. **The `mt5` command**: run `bash ${CLAUDE_PLUGIN_ROOT}/scripts/mt5 link`. It puts the short `mt5` command in `~/.local/bin` (nothing else changes). If it says to open a new terminal, include that in the next step.
2. **Installed**: Wine (`command -v wine`), the Wine prefix (`${MT5_WINEPREFIX:-$HOME/.mt5}/drive_c`), MT5 (`find <prefix>/drive_c -maxdepth 4 -iname terminal64.exe`), Windows Python (`<prefix>/drive_c/Python312/python.exe`).
3. **MT5 running and logged in**: the mt5 `terminal_status` tool. `SETUP_NEEDED` right after an install means Claude Code needs a restart.
4. **Algo Trading** on (`terminal.algo_trading_allowed` in `terminal_status`).
5. **Trading with Claude** (optional): `allow_trading` in `trading_settings`.
6. **Unattended trading** (optional, only if they asked about it or turned any of it on): `bash ${CLAUDE_PLUGIN_ROOT}/scripts/mt5 status`. Its last line is the runner's own next step.

Stop checking at the first thing missing: later checks depend on it.

## Answer

A short checklist, then the next step in a box of its own:

> **MT5 setup**
> ✅ `mt5` command
> ✅ MT5 installed
> ❌ MT5 logged in to a trade account
> ⬜ Algo Trading · ⬜ trading with Claude · ⬜ unattended trading
>
> **Next step** — in a terminal: `mt5 login`
> It asks your account number, the server exactly as your broker shows it (for example `Exness-MT5Trial9`) and your password. Type the password there only, never here. Then come back and run `/mt5:setup` again.

The next step for each missing item:

| Missing | Next step |
|---|---|
| `mt5` command not found in their terminal | Open a new terminal (or run `~/.local/bin/mt5`) |
| Anything in check 2 | `mt5 install` in a terminal (5–10 minutes, asks the Linux password once for system packages), then restart Claude Code |
| `SETUP_NEEDED` although installed | Restart Claude Code (`/exit`, then `claude`) |
| MT5 not running (`MT5_NOT_CONNECTED`) | `mt5 start`; if MT5 is open, a window inside it is waiting: close it, or `mt5 login` |
| Not logged in, or read-only login | `mt5 login` |
| Algo Trading off | Click the Algo Trading button in MT5 (green), or `mt5 login` |
| `allow_trading` off | Only if they want Claude to trade: `/plugin` → mt5 → configure → `allow_trading`, then restart Claude Code. Each trade still asks them |
| Unattended trading not ready | The last line of `mt5 status`; to write a strategy, `/mt5:strategy`; to activate one, `/mt5:strategies` |
| Everything done | Say so, and what they can do now: ask for prices or their positions, place a trade (it asks first), `/mt5:strategy` to write a strategy, `/mt5:strategies` for the library, `/mt5:report` |

Commands that ask for a password (`mt5 install`, `mt5 login`) are theirs to run in their own terminal: give the command, do not run it. Never ask for, read or store their broker password.
