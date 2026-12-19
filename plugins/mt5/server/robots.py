"""Robot strategies: compile their MQL5 code with MetaEditor and backtest them in MT5's Strategy
Tester, from the plugin's server (Windows Python, in Wine next to MT5).

  - The robot's code is checked, then the plugin puts a header of limits (#define CLAUDE_...) and
    its safety layer (robot/Guard.mqh, copied to MQL5/Include/ClaudeMT5) in front of it.
  - Backtests run in a second copy of MT5, "<MT5 folder> Tester" (run-server makes it, with
    hard links: almost no disk space; on Windows make_tester copies it to %LOCALAPPDATA%), because a running MT5 ignores a second start.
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
        elif "downloading of" in message and "completed" in message:
            stage = "Preparing the test"
        elif "history downloaded" in message or "downloading of" in message:
            stage = "Downloading price history: " + message.split(":", 1)[-1].strip()
        elif source == "Tester" and "testing started" in message:
            stage = "Testing"
        elif source == "Tester" and "last test passed" in message:
            stage = "Writing the report"
    return stage


def _tester_failure(lines):
    """Why the tester copy stopped without a report, from its journal."""
    if not lines:
        return "The tester copy of MT5 wrote nothing in its journal: it did not start."
    for source, message in lines:
        if source == "Network" and "authorization" in message and "failed" in message:
            return f"The tester copy of MT5 could not log in ({message}). " + (
                "Log in again in MT5 (File > Login to Trade Account)" if library.WINDOWS else "Run mt5 login in a terminal") + ", then backtest again."
    if not any(source == "Network" for source, _ in lines):
        if library.WINDOWS:
            return ("The tester copy of MT5 did not log in: MT5 has no saved account to start with. In MT5, File > Login to "
                    "Trade Account with \"Save password\" ticked, then backtest again.")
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


def _nothing_tested(lines, model):
    """MT5 writes a report even when it had nothing to test: the reason, from the tester's own log."""
    if any("ticks" in m and "cancel" in m for s, m in lines) and model == "real_ticks":
        return ("MT5 could not download this symbol's real ticks for the period, so nothing was tested. "
                "Backtest with model ohlc_m1, or a shorter and more recent period.")
    reasons = [m for s, m in lines if s == "Tester" and re.search(r"no history|error|cannot|not found|stop testing", m, re.I)]
    return "MT5 tested nothing (0 bars)" + (": " + reasons[-1] if reasons else ": try another period.")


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
    if library.WINDOWS:  # Program Files is read-only there, and MT5 keeps its data in another folder
        return install, mql5, os.path.join(os.environ["LOCALAPPDATA"], "mt5-autopilot", os.path.basename(install.rstrip("\\/")) + " Tester")
    return install, mql5, install.rstrip("\\/") + " Tester"


def make_tester(install, tester):
    """Windows: the tester copy of MT5, made on first use and refreshed when MT5 was updated."""
    os.makedirs(tester, exist_ok=True)
    for name in ("terminal64.exe", "metatester64.exe", "MetaEditor64.exe"):
        source, target = os.path.join(install, name), os.path.join(tester, name)
        if not os.path.exists(source):
            continue
        new = os.stat(source)
        if not os.path.exists(target) or (os.path.getsize(target), int(os.path.getmtime(target))) != (new.st_size, int(new.st_mtime)):
            shutil.copy2(source, target)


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


def _agent_logs(tester):
    return glob.glob(os.path.join(tester, "Tester", "Agent-*", "logs", "*.log"))


def _log_head(path):
    with open(path, "rb") as f:
        return f.read(200)


def _agent_mark(tester):
    """Where the tester's agent logs end now: {file: (size, first bytes)}. A day's log holds every
    run of the day, and can be very large."""
    return {path: (os.path.getsize(path), _log_head(path)) for path in _agent_logs(tester)}


def _agent_lines(tester, mark):
    """What the agent logged since the mark. MT5 sometimes empties a log: then it is read from its start."""
    lines = []
    for path in _agent_logs(tester):
        size, head = mark.get(path, (0, b""))
        if os.path.getsize(path) < size or _log_head(path)[:len(head)] != head:
            size = 0
        with open(path, "rb") as f:
            f.seek(size - size % 2)
            lines += f.read().decode("utf-16-le", "replace").lstrip("\ufeff").replace("\r", "").splitlines()
    return lines


def _robot_messages(lines):
    """What the robot printed in the tester: its refusals and errors."""
    refusals, problems = {}, []
    for line in lines:
        match = re.search(r"ClaudeMT5 REFUSED ([A-Z_]+)", line)
        if match:
            refusals[match.group(1)] = refusals.get(match.group(1), 0) + 1
        elif re.search(r"critical error|array out of range|zero divide|invalid pointer|OnInit|cannot load|failed|stopped because", line, re.I):
            problems.append(line.split("\t")[-1].strip()[:200])
    return refusals, problems[-10:]


# The first days of a period may have no prices (weekend, holidays) without any history missing.
HISTORY_SLACK = datetime.timedelta(days=10)


def check_history(first_day, symbol, start, end):
    """Refuse, before starting the tester, a period the broker has no prices for. first_day() gives
    the first day with prices from start on, or None when MT5 cannot tell (not downloaded yet)."""
    first = first_day()
    if first is None or first <= start + HISTORY_SLACK:
        return
    time.sleep(2)  # MT5 may still be loading: refuse only on the same answer twice
    if first_day() != first:
        return
    if first >= end:
        raise RobotError("NO_HISTORY", f"The broker has no {symbol} prices from {start} to {end}: they begin on {first}. Choose a period after that day.")
    raise RobotError("NO_HISTORY", f"The broker's {symbol} prices begin on {first}, after the start asked ({start}). Backtest again from {first} or later.")


def _history_note(lines, symbol, start):
    """The tester needs one-minute prices, which can begin later than the daily ones checked before."""
    for line in lines:
        match = re.search(re.escape(symbol) + r": history synchronized from (\d{4})\.(\d\d)\.(\d\d)", line)
        if match:
            first = datetime.date(*map(int, match.groups()))
            if first > start + HISTORY_SLACK:
                return f"The tester's {symbol} prices begin on {first}: nothing was tested from {start} to that day."
    return None


def _test_seconds(lines):
    """How long the test itself took, from the tester's journal (without starting and downloads)."""
    for source, message in reversed(lines):
        match = re.search(r"last test passed .* in (\d+):(\d+):(\d+(?:\.\d+)?)", message)
        if source == "Tester" and match:
            hours, minutes, seconds = match.groups()
            return round(int(hours) * 3600 + int(minutes) * 60 + float(seconds), 3)
    return None


def estimate(timings, sid, symbol, model, start, end):
    """(seconds in all, seconds of the test itself) expected from earlier backtests with this model,
    or None. The test grows with the period; starting MT5 does not. Best guide: the same strategy on
    the same symbol, then the same symbol, then any."""
    runs = [t for t in timings if t["model"] == model]
    if not runs:
        return None
    best = max(runs, key=lambda t: ((t["strategy"] == sid) + 1 if t["symbol"] == symbol else 0, t["run"] or ""))
    recent = sorted(runs, key=lambda t: t["run"] or "")[-5:]
    starting = sorted(t["seconds"] - t["test_seconds"] for t in recent)[len(recent) // 2]
    test = best["test_seconds"] / best["days"] * (end - start).days
    return starting + test, test


def _duration(seconds):
    if seconds < 60:
        return f"{max(5, 5 * round(seconds / 5))} s"
    return f"{round(seconds / 60)} min"


class _Progress:
    """The messages of a running backtest: its stage, and the time left when it can be told."""

    def __init__(self, say, expected):
        self.say, self.expected = say, expected
        self.started, self.download = time.time(), None
        self.stage, self.said_at = None, 0

    def left(self, stage, now):
        percent = re.search(r"(\d+)%", stage)
        if percent:
            done = int(percent.group(1))
            if self.download is None:
                self.download = (done, now)
            first, since = self.download
            if done <= first:
                return None
            return (100 - done) * (now - since) / (done - first) + (self.expected[1] if self.expected else 0)
        if stage.startswith("Downloading"):
            return None
        if not self.expected:
            return None
        if self.download:  # the time spent downloading was not in the estimate
            return None
        return self.expected[0] - (now - self.started)

    def update(self, stage):
        now = time.time()
        if stage == self.stage and now - self.said_at < 10:
            return
        left = self.left(stage, now)
        text = stage + (f" (about {_duration(left)} left)" if left and left > 0 else "")
        if stage != self.stage or (left and left > 0):
            self.say(text)
            self.said_at = now
        self.stage = stage


def _watch_tester(tester, ini, htm, timeout, progress):
    """Runs the tester copy until its report is written, or until it has stopped for good: MT5 may
    restart itself once (an update), which shows as a new start in its journal."""
    mark = _journal_mark(tester)
    try:
        proc = subprocess.Popen(_command(os.path.join(tester, "terminal64.exe"), [("/portable", None), ("/config:", ini)]),
                                cwd=tester, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError as err:
        raise RobotError("TOOL_MISSING", f"The tester copy of MT5 could not be started ({err}). Is MT5 installed (mt5 install)?")
    deadline, stopped_at = time.time() + timeout, None
    while not os.path.exists(htm):
        lines = _journal_since(mark)
        progress.update(_tester_stage(lines))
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
            raise RobotError("TIMEOUT", f"The backtest took more than {timeout // 60} minutes and was stopped (last: {progress.stage}). Try a shorter period.")
        time.sleep(2)


def backtest(terminal, account, meta, symbol, start, end, model, deposit, timeout=900, progress=None, timings=(), first_day=None):
    """Run the robot's .ex5 in the tester copy and read its report. progress(text) hears each stage;
    timings (library.timings) give the time left; first_day: see check_history."""
    install, mql5, tester = paths(terminal)
    ex5 = os.path.join(mql5, "Experts", FOLDER, meta["id"] + ".ex5")
    if not os.path.exists(ex5):
        raise RobotError("NOT_COMPILED", f"Strategy {meta['id']}'s robot is not compiled: compile_robot first.")
    if library.WINDOWS:
        make_tester(install, tester)
    if not os.path.exists(os.path.join(tester, "terminal64.exe")):
        raise RobotError("TESTER_NOT_READY", f"The tester copy of MT5 ({tester}) is missing. Restart Claude Code: the plugin makes it when it starts.")
    if first_day:
        check_history(first_day, symbol, start, end)
    lock = os.path.join(tester, "claude-backtest.lock")
    if os.path.exists(lock) and time.time() - os.path.getmtime(lock) < timeout + 60:
        raise RobotError("BACKTEST_BUSY", "Another backtest is running. Wait for it to finish.")
    with open(lock, "w") as f:
        f.write(str(os.getpid()))
    try:
        # The tester copy uses the main MT5's accounts and servers to download price history.
        shutil.copytree(os.path.join(os.path.dirname(mql5), "Config"), os.path.join(tester, "Config"), dirs_exist_ok=True)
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
        mark, agent_mark = _journal_mark(tester), _agent_mark(tester)
        tester_mark = _journal_mark(os.path.join(tester, "Tester"))
        expected = estimate(timings, meta["id"], symbol, model, start, end)
        started = time.time()
        htm = report + ".htm"
        _watch_tester(tester, ini, htm, timeout, _Progress(progress or (lambda text: None), expected))
        if not os.path.exists(htm):
            refusals, problems = _robot_messages(_agent_lines(tester, agent_mark))
            raise RobotError("BACKTEST_FAILED", " | ".join(problems) if problems else _tester_failure(_journal_since(mark)))
        time.sleep(1)
        summary = summarize(_report_values(_read_utf16(htm)))
        if summary["bars"] == 0:
            raise RobotError("BACKTEST_FAILED", _nothing_tested(_journal_since(tester_mark), model))
        agent = _agent_lines(tester, agent_mark)
        refusals, problems = _robot_messages(agent)
        result = {
            "symbol": symbol,
            "timeframe": meta["timeframe"],
            "from": start.isoformat(),
            "to": end.isoformat(),
            "model": model,
            "deposit": deposit,
            "currency": account.currency,
            "seconds": round(time.time() - started),
            "estimated_seconds": round(expected[0]) if expected else None,
            "test_seconds": _test_seconds(_journal_since(mark)),
            "summary": summary,
            "guard_refusals": refusals,
            "robot_problems": problems,
        }
        note = _history_note(agent, symbol, start)
        if note:
            result["history_note"] = note
        return result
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
