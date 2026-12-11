---
description: Check the MT5 setup on this computer and say the next step
allowed-tools: Bash(ls:*), Bash(find:*), Bash(wine --version), Bash(command -v:*), Bash(bash ${CLAUDE_PLUGIN_ROOT}/scripts/mt5 link)
---

Check, without installing or changing anything:

1. Wine: `command -v wine` and `wine --version`.
2. The Wine prefix: `${MT5_WINEPREFIX:-$HOME/.mt5}` (default `~/.mt5`) and whether it has `drive_c`.
3. MT5: `find <prefix>/drive_c -maxdepth 4 -iname terminal64.exe`.
4. Windows Python: `<prefix>/drive_c/Python312/python.exe`.

5. Run `bash ${CLAUDE_PLUGIN_ROOT}/scripts/mt5 link`: it puts the short `mt5` command in `~/.local/bin` (nothing else is changed). Every step below uses it; if it says to open a new terminal, tell the user.

Then tell the user the first missing step, and the steps after it:

- **Anything missing (Wine, prefix, MT5 or Python):** they run `mt5 install` in their own terminal. It installs the missing system packages with apt (it asks their Linux password), then MT5 from MetaQuotes, Python from python.org and the MetaTrader5 package from PyPI. It works on a desktop PC and on a VPS with no screen. Do not run it for them.
- **All installed:** they run `mt5 login` in their own terminal (not through you: it asks for their broker password). It logs MT5 in, saves the password inside MT5 and turns on Algo Trading, with no screen needed. Then `/mt5:status`.
- **To trade while away:** settings under `/plugin` → mt5 → configure (`allow_trading`, `autonomous_mode`, `strategy` and the limits), with `/mt5:strategy` to write the strategy, then `mt5 autotrade once` to try one check and `mt5 autotrade install` to keep it running (`mt5 stop` is the emergency stop). `/mt5:report` tells them later what happened.

Never ask for, read or store their broker password: they type it only into MT5.
