"""Robot strategies: compile their MQL5 code with MetaEditor and backtest them in MT5's Strategy
Tester, from the plugin's server (Windows Python, in Wine next to MT5).

  - The robot's code is checked, then the plugin puts a header of limits (#define CLAUDE_...) and
    its safety layer (robot/Guard.mqh, copied to MQL5/Include/ClaudeMT5) in front of it.
  - Backtests run in a second copy of MT5, "<MT5 folder> Tester" (run-server.sh makes it, with
    hard links: almost no disk space), because a running MT5 ignores a second start.
"""
import datetime
import glob
import html
import os
import re
import shutil
import subprocess
import sys
import time

import library

GUARD = os.path.join(os.path.dirname(os.path.abspath(__file__)), "robot", "Guard.mqh")
FOLDER = "ClaudeMT5"  # under MQL5/Experts and MQL5/Include
MODELS = {"every_tick": 0, "ohlc_m1": 1, "open_prices": 2, "real_ticks": 4}
TIMEFRAMES = {"M1": "M1", "M5": "M5", "M15": "M15", "M30": "M30", "H1": "H1", "H4": "H4", "D1": "Daily"}

# Things the robot's own code may not use: it trades only through the Claude* functions, and stays
# inside MT5 (no DLLs, no web, no files outside its sandbox, no changing the limits).
FORBIDDEN = [
    (r"\bOrderSend(Async)?\b", "OrderSend: trade only through the Claude* functions"),
    (r"\bCTrade\b|ClaudeTrade_", "CTrade: trade only through the Claude* functions"),
    (r"\bClaude[A-Za-z]*_\b", "the Guard's internal functions (ending in _)"),
    (r"#\s*include\s*<\s*Trade", "the Trade library: trade only through the Claude* functions"),
    (r"#\s*import\b", "#import (DLLs and other programs)"),
    (r"\bWebRequest\b|\bSocket[A-Z][A-Za-z]*\b|\bSendFTP\b|\bSendMail\b|\bSendNotification\b", "network functions"),
    (r"#\s*(define|undef)\s+CLAUDE_", "changing the plugin's CLAUDE_ limits"),
    (r"\bTerminalClose\b|\bExpertRemove\b", "closing the terminal or removing robots"),
    (r"\bFILE_COMMON\b|\bFileDelete\b|\bFileMove\b", "the common file folder, deleting or moving files"),
    (r"\bGlobalVariable(Set|Del|sDeleteAll|Temp)", "changing terminal global variables"),
    (r"#\s*include\s*<\s*ClaudeMT5", "including the Guard yourself (the plugin includes it)"),
]


class RobotError(library.LibraryError):
    pass


def _run(exe, args, cwd, timeout):
    r"""Start a Windows program (MetaEditor, the tester's terminal). args: (flag, value) pairs, value
    a path or None. MT5's programs want the quotes after the colon (/compile:"C:\Program Files\..."),
    which Python's usual quoting does not do, so the command line is written here. Tests replace
    the program with MT5_ROBOT_EXEC, a script that acts like it."""
    try:
        return subprocess.run(_command(exe, args), cwd=cwd, timeout=timeout, capture_output=True).returncode
    except subprocess.TimeoutExpired:
        raise RobotError("TIMEOUT", f"{os.path.basename(exe)} took more than {timeout // 60} minutes and was stopped.")
    except OSError as err:
        raise RobotError("TOOL_MISSING", f"{exe} could not be started ({err}). Is MT5 installed (mt5 install)?")


def _command(exe, args):
    fake = os.environ.get("MT5_ROBOT_EXEC")
    if fake:
        return [sys.executable, fake, os.path.basename(exe)] + [flag + (value or "") for flag, value in args]
    return f'"{exe}" ' + " ".join(flag + (f'"{value}"' if value else "") for flag, value in args)


def _journal_mark(folder):
    """Where an MT5 copy's journal ends now: (file, size)."""
    path = os.path.join(folder, "logs", time.strftime("%Y%m%d") + ".log")
    return path, os.path.getsize(path) if os.path.exists(path) else 0


def _journal_since(mark):
    """The journal lines written since the mark, as (source, message); a new day's file in full."""
    path, offset = mark
    today = os.path.join(os.path.dirname(path), time.strftime("%Y%m%d") + ".log")
    lines = []
    for name, start in [(path, offset)] + ([(today, 0)] if today != path else []):
        if os.path.exists(name):
            data = open(name, "rb").read()[start - start % 2:]
            lines += data.decode("utf-16-le", "replace").lstrip("\ufeff").replace("\r", "").splitlines()
    return [(f[3], f[4]) for f in (line.split("\t") for line in lines) if len(f) >= 5]


def _tester_stage(lines):
    """What the tester copy is doing, in a few words, from its journal."""
    stage = "Starting the tester copy of MT5"
    for source, message in lines:
        if source == "Network" and "authorized on" in message:
            stage = "Logged in; preparing the test"
        elif "history downloaded" in message or "downloading of" in message:
            stage = "Downloading price history: " + message.split(":", 1)[-1].strip()
        elif source == "Tester" and "testing started" in message:
            stage = "Testing"
    return stage


def _tester_failure(lines):
    """Why the tester copy stopped without a report, from its journal."""
    if not lines:
        return "The tester copy of MT5 wrote nothing in its journal: it did not start."
    for source, message in lines:
        if source == "Network" and "authorization" in message and "failed" in message:
            return f"The tester copy of MT5 could not log in ({message}). Run mt5 login in a terminal, then backtest again."
    if not any(source == "Network" for source, _ in lines):
        if not os.environ.get("DISPLAY"):
            return ("The tester copy of MT5 stopped at once: the plugin's server has no screen to open it on. "
                    "Update the plugin (0.5.5 or later) and restart Claude Code.")
        return ("The tester copy of MT5 did not log in: MT5 has no saved account to start with. Run mt5 login in a "
                "terminal (it saves the account), then backtest again.")
    history = [m for s, m in lines if ("history" in m.lower()) and re.search(r"error|fail|not |no ", m, re.I)]
    if history:
        return "The price history could not be downloaded: " + history[-1]
    tail = [f"{s}: {m}" for s, m in lines if "bind error" not in m][-4:]
    return "The tester stopped without a report. Its journal ends with: " + " | ".join(tail)


def _read_utf16(path):
    with open(path, "rb") as f:
        raw = f.read()
    for codec in ("utf-16", "utf-8"):
        try:
            return raw.decode(codec).replace("\r", "")
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1").replace("\r", "")


def check_code(code):
    if not isinstance(code, str) or not code.strip():
        raise RobotError("INVALID_REQUEST", "code is the robot's MQL5 source.")
    if len(code) > 200000:
        raise RobotError("INVALID_REQUEST", "The code is over 200000 characters.")
    plain = re.sub(r"//[^\n]*|/\*.*?\*/", " ", code, flags=re.S)  # comments may mention anything
    plain = re.sub(r'"(\\.|[^"\\])*"', '""', plain)                 # and so may strings
    problems = ["it uses " + why for pattern, why in FORBIDDEN if re.search(pattern, plain)]
    if not re.search(r"\b(void|int)\s+OnTick\s*\(", plain) and not re.search(r"\bvoid\s+OnTimer\s*\(", plain):
        problems.append("it has no OnTick (or OnTimer): a robot needs one")
    if not re.search(r"\bClaudeNewBar\s*\(", plain):
        problems.append("it never calls ClaudeNewBar: call it first in OnTick (it also tells the plugin when a finishing robot is done)")
    if problems:
        raise RobotError("CODE_REFUSED", "The plugin does not compile this code: " + "; ".join(problems) + ". See /mt5:robot for the Guard's Claude* functions and the rules.")


def header(meta, settings):
    """The limits the robot is compiled with: the plugin's settings and the strategy's own."""
    limits = meta.get("limits", {})
    lines = [
        f"// Generated by the mt5 plugin for strategy {meta['id']} (rules v{meta['version']}). The limits below come",
        "// from the plugin's settings and the strategy's limits; the robot's code follows the marker line.",
        f'#define CLAUDE_STRATEGY "{meta["id"]}"',
        f"#define CLAUDE_MAGIC {meta['magic']}",
        f'#define CLAUDE_SYMBOLS "{",".join(meta["symbols"])}"',
        f"#define CLAUDE_TIMEFRAME PERIOD_{meta['timeframe']}",
        f"#define CLAUDE_MAX_VOLUME {settings.max_volume}",
        f"#define CLAUDE_REQUIRE_SL {'true' if settings.require_stop_loss else 'false'}",
        f"#define CLAUDE_ALLOW_LIVE {'true' if settings.allow_live else 'false'}",
        f"#define CLAUDE_MAX_ACCOUNT_POSITIONS {settings.max_open_positions}",
        f"#define CLAUDE_MAX_ACCOUNT_ORDERS_PER_DAY {settings.max_orders_per_day}",
        f"#define CLAUDE_MAX_DAILY_LOSS_PCT {settings.max_daily_loss_percent}",
        f"#define CLAUDE_MAX_POSITIONS {int(limits.get('max_positions', 0))}",
        f"#define CLAUDE_MAX_TRADES_PER_DAY {int(limits.get('max_trades_per_day', 0))}",
        f"#define CLAUDE_RISK_PCT {float(limits.get('risk_percent', 0))}",
        f"#include <{FOLDER}/Guard.mqh>",
        "// ---- the robot's code ----",
    ]
    return "\n".join(lines) + "\n"


def limits_of(meta, settings):
    """Only the #define lines of the header: what a robot's limits are, to compare later."""
    return "\n".join(line for line in header(meta, settings).splitlines() if line.startswith("#define"))


def paths(terminal):
    """Where MT5 is, from terminal_info(): (install folder, MQL5 folder, tester copy folder)."""
    install = terminal.path
    mql5 = os.path.join(terminal.data_path, "MQL5")
    return install, mql5, install.rstrip("\\/") + " Tester"


def compile_robot(terminal, meta, code, settings):
    """Write <MQL5>/Experts/ClaudeMT5/<id>.mq5 (header + code) and compile it. Returns a dict with
    ok, errors, warnings (lines numbered as in the robot's own code) and the .ex5 path."""
    check_code(code)
    install, mql5, _ = paths(terminal)
    include = os.path.join(mql5, "Include", FOLDER)
    experts = os.path.join(mql5, "Experts", FOLDER)
    os.makedirs(include, exist_ok=True)
    os.makedirs(experts, exist_ok=True)
    shutil.copyfile(GUARD, os.path.join(include, "Guard.mqh"))
    head = header(meta, settings)
    offset = head.count("\n")
    source = os.path.join(experts, meta["id"] + ".mq5")
    log = os.path.join(experts, meta["id"] + ".log")
    ex5 = os.path.join(experts, meta["id"] + ".ex5")
    for old in (log, ex5):
        if os.path.exists(old):
            os.remove(old)
    with open(source, "w", encoding="utf-8") as f:
        f.write(head + code)
    _run(os.path.join(install, "MetaEditor64.exe"), [("/compile:", source), ("/log:", log)], install, 180)
    if not os.path.exists(log):
        raise RobotError("COMPILE_FAILED", "MetaEditor wrote no log: it may not be installed, or MT5's folder moved.")
    errors, warnings = [], []
    name = re.escape(meta["id"] + ".mq5")
    for line in _read_utf16(log).splitlines():
        match = re.search(name + r"\((\d+),(\d+)\)\s*:\s*(error|warning)\s+(\d+):\s*(.*)", line)
        if match:
            row, col, kind, code_no, text = match.groups()
            row = int(row) - offset
            item = {"line": row if row > 0 else None, "column": int(col), "code": int(code_no), "message": text.strip()}
            if row <= 0:
                item["note"] = "in the plugin's header or Guard: tell the user, this is a plugin bug"
            (errors if kind == "error" else warnings).append(item)
        elif re.search(r"\b(error|warning)\b", line) and "Guard.mqh" in line:
            (errors if " error " in line else warnings).append({"line": None, "message": line.strip(), "note": "in the plugin's Guard.mqh"})
    ok = not errors and os.path.exists(ex5)
    if not ok and not errors:
        errors.append({"line": None, "message": "No .ex5 was produced; the log's last lines: " + " | ".join(_read_utf16(log).splitlines()[-3:])})
    return {"ok": ok, "errors": errors[:30], "warnings": warnings[:30], "ex5": ex5}


# ---------------------------------------------------------------- backtests

def _report_values(text):
    """The figures of the tester's HTML report: {label: value}."""
    out = {}
    for label, value in re.findall(r"<td[^>]*>([^<]{1,80}?):</td>\s*<td[^>]*><b>([^<]*)</b>", text):
        out.setdefault(html.unescape(label).strip(), html.unescape(value).strip())
    return out


def _number(raw):
    if raw is None:
        return None
    match = re.match(r"^\s*(-?[\d\s]*\.?\d+)", raw.replace(" ", " "))
    if not match:
        return None
    value = float(match.group(1).replace(" ", ""))
    return int(value) if value.is_integer() and "." not in match.group(1) else value


def _percent(raw):
    match = re.search(r"\((-?[\d.]+)%\)", raw or "") or re.match(r"^\s*(-?[\d.]+)%", raw or "")
    return float(match.group(1)) if match else None


def summarize(values):
    v = values.get
    trades = _number(v("Total Trades"))
    return {
        "initial_deposit": _number(v("Initial Deposit")),
        "net_profit": _number(v("Total Net Profit")),
        "gross_profit": _number(v("Gross Profit")),
        "gross_loss": _number(v("Gross Loss")),
        "profit_factor": _number(v("Profit Factor")),
        "expected_payoff": _number(v("Expected Payoff")),
        "max_balance_drawdown": v("Balance Drawdown Maximal"),
        "max_equity_drawdown_percent": _percent(v("Equity Drawdown Relative")),
        "recovery_factor": _number(v("Recovery Factor")),
        "sharpe_ratio": _number(v("Sharpe Ratio")),
        "trades": trades,
        "won_percent": _percent(v("Profit Trades (% of total)")),
        "long_trades": v("Long Trades (won %)"),
        "short_trades": v("Short Trades (won %)"),
        "largest_loss": _number(v("Largest loss trade") or v("Largest  loss trade")),
        "max_consecutive_losses": v("Maximum consecutive losses ($)"),
        "history_quality": v("History Quality"),
        "bars": _number(v("Bars")),
    }


def _agent_log_lines(tester, since):
    """What the robot printed in the tester: its refusals and errors, newest log only."""
    logs = [p for p in glob.glob(os.path.join(tester, "Tester", "Agent-*", "logs", "*.log")) if os.path.getmtime(p) >= since - 5]
    refusals, problems = {}, []
    for path in logs:
        for line in _read_utf16(path).splitlines():
            match = re.search(r"ClaudeMT5 REFUSED ([A-Z_]+)", line)
            if match:
                refusals[match.group(1)] = refusals.get(match.group(1), 0) + 1
            elif re.search(r"critical error|array out of range|zero divide|invalid pointer|OnInit|cannot load|failed|stopped because", line, re.I):
                problems.append(line.split("\t")[-1].strip()[:200])
    return refusals, problems[-10:]


def _watch_tester(tester, ini, htm, timeout, progress):
    """Runs the tester copy until its report is written, or until it has stopped for good: MT5 may
    restart itself once (an update), which shows as a new start in its journal."""
    mark = _journal_mark(tester)
    try:
        proc = subprocess.Popen(_command(os.path.join(tester, "terminal64.exe"), [("/portable", None), ("/config:", ini)]),
                                cwd=tester, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError as err:
        raise RobotError("TOOL_MISSING", f"The tester copy of MT5 could not be started ({err}). Is MT5 installed (mt5 install)?")
    deadline, stopped_at, said = time.time() + timeout, None, None
    while not os.path.exists(htm):
        lines = _journal_since(mark)
        stage = _tester_stage(lines)
        if stage != said:
            progress(stage)
            said = stage
        if proc.poll() is not None:
            stopped_at = stopped_at or time.time()
            starts = sum("started for" in m for s, m in lines)
            ends = sum(m.startswith("shutdown with") for s, m in lines)
            if starts <= ends and time.time() - stopped_at > 15:
                return
        else:
            stopped_at = None
        if time.time() > deadline:
            proc.kill()
            raise RobotError("TIMEOUT", f"The backtest took more than {timeout // 60} minutes and was stopped (last: {said}). Try a shorter period.")
        time.sleep(2)


def backtest(terminal, account, meta, symbol, start, end, model, deposit, timeout=900, progress=None):
    """Run the robot's .ex5 in the tester copy and read its report. progress(text) hears each stage."""
    install, mql5, tester = paths(terminal)
    ex5 = os.path.join(mql5, "Experts", FOLDER, meta["id"] + ".ex5")
    if not os.path.exists(ex5):
        raise RobotError("NOT_COMPILED", f"Strategy {meta['id']}'s robot is not compiled: compile_robot first.")
    if not os.path.exists(os.path.join(tester, "terminal64.exe")):
        raise RobotError("TESTER_NOT_READY", f"The tester copy of MT5 ({tester}) is missing. Restart Claude Code: the plugin makes it when it starts.")
    lock = os.path.join(tester, "claude-backtest.lock")
    if os.path.exists(lock) and time.time() - os.path.getmtime(lock) < timeout + 60:
        raise RobotError("BACKTEST_BUSY", "Another backtest is running. Wait for it to finish.")
    with open(lock, "w") as f:
        f.write(str(os.getpid()))
    try:
        # The tester copy uses the main MT5's accounts and servers to download price history.
        shutil.copytree(os.path.join(install, "Config"), os.path.join(tester, "Config"), dirs_exist_ok=True)
        target = os.path.join(tester, "MQL5", "Experts", FOLDER)
        os.makedirs(target, exist_ok=True)
        shutil.copyfile(ex5, os.path.join(target, meta["id"] + ".ex5"))
        # The tester keeps the inputs of the last run of an Expert Advisor and reuses them: a new
        # version of the robot would be tested with the old one's input values.
        saved = os.path.join(tester, "MQL5", "Profiles", "Tester", meta["id"] + ".set")
        if os.path.exists(saved):
            os.remove(saved)
        report = os.path.join(tester, "claude-report")
        for old in glob.glob(report + "*"):
            os.remove(old)
        ini = os.path.join(tester, "claude-tester.ini")
        lines = [
            "[Tester]",
            f"Expert={FOLDER}\\{meta['id']}.ex5",
            f"Symbol={symbol}",
            f"Period={TIMEFRAMES[meta['timeframe']]}",
            f"Model={MODELS[model]}",
            "Optimization=0",
            f"FromDate={start.strftime('%Y.%m.%d')}",
            f"ToDate={end.strftime('%Y.%m.%d')}",
            f"Deposit={deposit}",
            f"Currency={account.currency}",
            f"Leverage={account.leverage}",
            "Report=claude-report",
            "ReplaceReport=1",
            "ShutdownTerminal=1",
        ]
        with open(ini, "w", encoding="ascii", newline="\r\n") as f:
            f.write("\n".join(lines) + "\n")
        mark = _journal_mark(tester)
        started = time.time()
        htm = report + ".htm"
        _watch_tester(tester, ini, htm, timeout, progress or (lambda text: None))
        if not os.path.exists(htm):
            refusals, problems = _agent_log_lines(tester, started)
            raise RobotError("BACKTEST_FAILED", " | ".join(problems) if problems else _tester_failure(_journal_since(mark)))
        time.sleep(1)
        values = _report_values(_read_utf16(htm))
        refusals, problems = _agent_log_lines(tester, started)
        return {
            "symbol": symbol,
            "timeframe": meta["timeframe"],
            "from": start.isoformat(),
            "to": end.isoformat(),
            "model": model,
            "deposit": deposit,
            "currency": account.currency,
            "seconds": round(time.time() - started),
            "summary": summarize(values),
            "guard_refusals": refusals,
            "robot_problems": problems,
        }
    finally:
        try:
            os.remove(lock)
        except OSError:
            pass


def parse_day(raw, name):
    try:
        return datetime.date.fromisoformat(raw)
    except (TypeError, ValueError):
        raise RobotError("INVALID_REQUEST", f"{name} is a date like 2026-06-01.")


# ---------------------------------------------------------------- live robots

LIVE = "live"  # MQL5/Experts/ClaudeMT5/live/<id>.ex5: the version put to work, never overwritten by a compile


def put_live(terminal, meta):
    """Freeze the backtested .ex5 as the one MT5 runs, and clear its finishing flag."""
    _, mql5, _ = paths(terminal)
    work = os.path.join(mql5, "Experts", FOLDER, meta["id"] + ".ex5")
    if not os.path.exists(work):
        raise RobotError("NOT_COMPILED", f"Strategy {meta['id']}'s compiled robot is missing: compile_robot and backtest_robot again.")
    live = os.path.join(mql5, "Experts", FOLDER, LIVE)
    os.makedirs(live, exist_ok=True)
    shutil.copyfile(work, os.path.join(live, meta["id"] + ".ex5"))
    set_finishing(terminal, meta["id"], False)


def set_finishing(terminal, sid, on):
    """The flag the Guard reads in MT5's common folder: no new trades, manage the open ones."""
    folder = os.path.join(terminal.commondata_path, "Files", FOLDER)
    os.makedirs(folder, exist_ok=True)
    flag = os.path.join(folder, sid + ".finishing")
    done = os.path.join(folder, sid + ".finished")
    if os.path.exists(done):
        os.remove(done)  # from an earlier time it finished
    if on:
        with open(flag, "w") as f:
            f.write("finishing\n")
    elif os.path.exists(flag):
        os.remove(flag)
