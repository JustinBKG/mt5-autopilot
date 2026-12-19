"""The mt5 command and the unattended trading runner on Windows (Linux: mt5 and autotrade.sh, next
to this file; the same commands and the same rules).

  mt5 install            install MT5 (if there is none) and the plugin's Python (once)
  mt5 login              choose the account MT5 uses, and check that it logs in again by itself
  mt5 start              open MT5

  mt5 strategy list      your strategies: status, symbols, timeframe, version
  mt5 strategy show <id>
  mt5 strategy activate <id>   also: pause <id>, retire <id> (an active one finishes its trades)

  mt5 robots             your active robots (Expert Advisors), and whether MT5 runs them
  mt5 robots apply       restart MT5 with exactly the active robots (the runner does it by itself)

  mt5 autotrade once     one unattended check now, of every active Claude strategy
  mt5 autotrade install  keep checking after each candle close of your strategies, in the background
  mt5 autotrade uninstall
  mt5 stop               EMERGENCY STOP: no new orders and no more checks, until "mt5 resume"
  mt5 resume
  mt5 status             settings, runner, MT5 and today's log
  mt5 summary [days]     what the runner did (Claude's /mt5:report uses it)

  mt5 where              the plugin's folder

Your broker password is typed only into MT5, never into a Claude chat.
"""
import collections
import datetime
import os
import re
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
# This folder first: the server has another robots.py (compiling and backtests).
sys.path[:0] = [HERE, os.path.join(ROOT, "server")]
import library     # noqa: E402
import robots      # noqa: E402
import strategies  # noqa: E402
import winmt5      # noqa: E402

DIR = library.base_dir()
LOGS = os.path.join(DIR, "logs")
STOP = os.path.join(DIR, "STOP")
BIN = os.path.join(winmt5.HOME, "bin")
RUNNER_LOCK, RUNNER_PIDS = os.path.join(DIR, "runner.lock"), os.path.join(DIR, "runner.pids")
RUN_KEY, RUN_NAME = r"Software\Microsoft\Windows\CurrentVersion\Run", "mt5-autotrade"
UPDATED = 75      # the runner's exit code for "start me again as the new version" (see launcher.py)
AFTER_CLOSE = 60  # seconds after a candle's close


def log_path(day=None):
    return os.path.join(LOGS, f"{day or datetime.date.today()}.log")


def log(text):
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {text}"
    if sys.stdout:  # none when the runner is in the background
        print(line, flush=True)
    with open(log_path(), "a", encoding="utf-8") as f:
        f.write(line + "\n")


def version_of(root):
    try:
        with open(os.path.join(root, ".claude-plugin", "plugin.json"), encoding="utf-8") as f:
            return re.search(r'"version":\s*"([^"]*)"', f.read()).group(1)
    except (OSError, AttributeError):
        return ""


def parts(version):
    return tuple(int(n) for n in re.findall(r"\d+", version))


def on(name):
    return robots.on(robots.setting(name, False))


def mt5_running():
    exe = winmt5.terminal()
    return bool(exe and winmt5.pids(exe))


def claude_exe():
    path = shutil.which("claude")
    usual = os.path.join(os.environ["USERPROFILE"], ".local", "bin", "claude.exe")
    return path or (usual if os.path.exists(usual) else None)


def git_bash():
    """Claude Code runs the plugin's check of each trade with Git Bash, and blocks trades without it."""
    git = shutil.which("git")
    for path in (os.environ.get("CLAUDE_CODE_GIT_BASH_PATH"), git and os.path.join(os.path.dirname(os.path.dirname(git)), "bin", "bash.exe"),
                 os.path.join(os.environ.get("ProgramFiles", ""), "Git", "bin", "bash.exe"),
                 os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Git", "bin", "bash.exe")):
        if path and os.path.exists(path):
            return path
    return None


def not_ready():
    """The first reason a check would not run now, with its fix; None when everything is ready."""
    if os.path.exists(STOP):
        return "the emergency stop is on. Fix: mt5 resume"
    for name in ("allow_trading", "unattended_trading"):
        if not on(name):
            return f"{name} is off. Fix: in Claude Code, /plugin -> mt5 -> configure -> {name} on"
    if not strategies.claude_working():
        return ("no Claude strategy is active (robots run anyway: mt5 robots). Fix: /mt5:strategy in Claude Code writes one, "
                "then mt5 strategy activate <id> (mt5 strategy list shows them)")
    if not claude_exe():
        return "the claude command is not found. Fix: install Claude Code (https://claude.com/claude-code) and log in once by running claude"
    if not git_bash():
        return "Git for Windows is not installed, and Claude Code needs it to check each trade. Fix: https://git-scm.com/downloads/win"
    return None


OFFSET_CODE = """
import sys, time
import MetaTrader5 as m
best = None
if m.initialize(sys.argv[1], timeout=15000):
    for s in m.symbols_get() or ():
        if s.visible:
            t = m.symbol_info_tick(s.name)
            if t and t.time and (best is None or t.time > best):
                best = t.time
if best:
    diff = best - time.time()
    hours = round(diff / 3600)
    if abs(diff - hours * 3600) < 300 and -12 <= hours <= 14:
        print(hours * 3600)
"""
ACCOUNT_CODE = """
import sys
import MetaTrader5 as m
if m.initialize(sys.argv[1], timeout=20000):
    a, t = m.account_info(), m.terminal_info()
    if a and a.login and t.connected:
        print(a.login, int(bool(t.trade_allowed)), {0: 'demo', 1: 'contest'}.get(a.trade_mode, 'LIVE'), a.server)
"""


def ask_mt5(code):
    """Runs a few lines with the MetaTrader5 package in their own process; their output."""
    python = os.path.join(winmt5.HOME, "python", "python.exe")
    try:
        out = subprocess.run([python, "-c", code, winmt5.terminal() or ""], capture_output=True, text=True, timeout=60, creationflags=winmt5.NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return out.stdout.strip()


def broker_offset():
    """The broker's clock minus UTC, in seconds (0 if MT5 cannot tell now). Kept for a day."""
    cache = os.path.join(DIR, "broker-offset")
    kept = None
    if os.path.exists(cache):
        with open(cache) as f:
            kept = int(f.read().strip() or 0)
        if time.time() - os.path.getmtime(cache) < 86400:
            return kept
    answer = ask_mt5(OFFSET_CODE)
    if re.fullmatch(r"-?\d+", answer):
        with open(cache, "w") as f:
            f.write(answer)
        return int(answer)
    return kept or 0


def next_check():
    over_h1 = any(library.TIMEFRAME_MINUTES.get(m["timeframe"], 60) > 60 for m in strategies.claude_working())
    return library.next_check(DIR, int(time.time()), broker_offset() if over_h1 else 0, AFTER_CLOSE)


def check(due=None, show=False):
    """One check of the strategies due (None: every active or finishing Claude strategy). 0 when done."""
    why = not_ready()
    if why:
        log(f"no check: {why}")
        return 1
    if not mt5_running():
        exe = winmt5.terminal()
        if not exe:
            log("no check: MT5 is not installed. Fix: mt5 install")
            return 1
        log("MT5 is not running: starting it (about 90 seconds).")
        winmt5.start(exe)
        time.sleep(90)
    with open(os.path.join(ROOT, "commands", "autotrade.md"), encoding="utf-8") as f:
        prompt = f.read().split("---\n", 2)[2]
    names = ",".join(due) if due else ""
    prompt += f"\n\nStrategies due at this check: {names or 'all active and finishing Claude strategies'}"
    with open(os.path.join(DIR, "run.lock"), "a+") as held:
        if not robots.lock(held, wait=False):
            log("skipped: the previous check is still running.")
            return 3
        log(f"check started ({names or 'all strategies'})")
        if show:
            print("Claude is checking the market by your strategy (1 to 3 minutes)...", flush=True)
        try:
            # The prompt goes through stdin: an npm install of Claude Code is a .cmd file, which cuts arguments at a line break.
            out = subprocess.run([claude_exe(), "-p", "--tools", "", "--allowedTools", "mcp__plugin_mt5_mt5", "--no-session-persistence"],
                                 input=prompt.encode(), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=1200, cwd=DIR,
                                 env=dict(os.environ, MT5_AUTONOMOUS_RUN="1"), creationflags=winmt5.NO_WINDOW)
            code, text = out.returncode, out.stdout
        except subprocess.TimeoutExpired as err:
            code, text = 124, err.output or b""
        text = text.decode("utf-8", "replace").replace("\r", "")
        with open(log_path(), "a", encoding="utf-8") as f:
            f.write(text.rstrip("\n") + "\n")
        if show:
            print(text)
        log(f"check finished (exit {code})")
        return code


ONCE = {
    0: """
Done: above is Claude's report of this check (it is also in the log: mt5 status).
Happy with what it saw and decided? Run "mt5 autotrade once" a few more times, then
"mt5 autotrade install" to keep it running. To change the rules: /mt5:strategy in Claude Code.""",
    1: "Nothing was checked: the line above says why and how to fix it.",
    3: "",
    124: "The check took more than 20 minutes and was stopped. Run it again; if it repeats, ask Claude Code to read the log (mt5 status).",
}
FAILED = """
The check failed. The lines above say why. Most often:
  - Claude Code is not logged in on this computer: run "claude" once and log in.
  - Your Claude usage limit is reached: it works again when the limit resets.
  - MT5 is not ready: in Claude Code, /mt5:status says what is missing."""


def newer_version():
    """The folder of a newer installed version of the plugin, or None."""
    import launcher
    root = launcher.newest()
    if not root or parts(version_of(root)) <= parts(version_of(ROOT)):
        return None
    try:  # still being installed: next time
        with open(os.path.join(root, "scripts", "mt5_windows.py"), encoding="utf-8") as f:
            compile(f.read(), "mt5_windows.py", "exec")
    except (OSError, SyntaxError):
        return None
    return root


def run():
    """The loop. Every minute it reads the library again, so strategies activated, paused or changed
    meanwhile count from their next candle close."""
    with open(RUNNER_LOCK, "a+") as held:
        if not robots.lock(held, wait=False):
            print("The runner is already running (mt5 status).") if sys.stdout else None
            return 0
        with open(RUNNER_PIDS, "w") as f:
            f.write(f"{os.environ.get('MT5_LAUNCHER_PID', '')} {os.getpid()}")
        log(f"runner {version_of(ROOT)} started: a check {AFTER_CLOSE} s after each candle close of the active Claude strategies")
        target, due, idle, watched, looked = None, None, False, 0, 0
        while True:
            for job, every in ((lambda: robots.apply(True), 0), (robots.watch, 300)):
                if every and time.time() - watched < every:
                    continue
                if every:
                    watched = time.time()
                for line in output(job):
                    log(line)
            now = time.time()
            if target and now >= target:
                check(due)
                target = None
                continue
            if now - looked >= 300:  # between checks: a newer version of the plugin takes over
                looked = now
                new = newer_version()
                if new:
                    log(f"plugin updated from {version_of(ROOT)} to {version_of(new)}: the runner goes on with the new version.")
                    return UPDATED
            at, ids = next_check()
            if at is None:
                if not idle:
                    log("waiting: no Claude strategy is active (mt5 strategy list)")
                    write_next("none")
                idle, target = True, None
                time.sleep(60)
                continue
            idle = False
            if (at, ids) != (target, due):
                write_next(time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(at)) + f" ({','.join(ids)})")
                log(f"next check at {time.strftime('%H:%M', time.localtime(at))}: {','.join(ids)}")
            target, due = at, ids
            time.sleep(min(60, max(1, at - time.time())))


def output(job):
    """The lines a function printed; an error in it is a line too: the loop goes on."""
    import contextlib
    import io
    text = io.StringIO()
    with contextlib.redirect_stdout(text):
        try:
            job()
        except Exception as err:
            print(f"robots: {type(err).__name__}: {err}")
    return [line for line in text.getvalue().splitlines() if line.strip()]


def write_next(text):
    with open(os.path.join(DIR, "next-check"), "w") as f:
        f.write(text + "\n")


def runner_on():
    if not os.path.exists(RUNNER_LOCK):
        return False
    with open(RUNNER_LOCK, "a+") as held:
        return not robots.lock(held, wait=False)


def installed():
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            return bool(winreg.QueryValueEx(key, RUN_NAME)[0])
    except OSError:
        return False


def end_runner():
    """Ends the background runner (its launcher first, or it would start it again) and a check it is
    running. MT5 is left alone."""
    try:
        with open(RUNNER_PIDS) as f:
            launcher, runner = (f.read().split(" ") + [""])[:2]
    except OSError:
        return
    table = winmt5.processes()
    names = {pid: os.path.basename(path).lower() for pid, _, path in table}
    for pid in [int(p) for p in (launcher, runner) if p.strip().isdigit()]:
        if names.get(pid, "") in ("python.exe", "pythonw.exe"):
            subprocess.run(["taskkill", "/f", "/pid", str(pid)], capture_output=True, creationflags=winmt5.NO_WINDOW)
    for pid, parent, path in table:
        if str(parent) == runner.strip() and os.path.basename(path).lower() in ("claude.exe", "cmd.exe", "node.exe"):
            subprocess.run(["taskkill", "/f", "/pid", str(pid)], capture_output=True, creationflags=winmt5.NO_WINDOW)
    os.remove(RUNNER_PIDS)


def install_runner():
    import winreg
    link()
    pythonw, launcher = os.path.join(winmt5.HOME, "python", "pythonw.exe"), os.path.join(BIN, "mt5.py")
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
        winreg.SetValueEx(key, RUN_NAME, 0, winreg.REG_SZ, f'"{pythonw}" "{launcher}" autotrade run')
    if not runner_on():
        for flags in (0x01000000 | 0x00000008, 0x00000008):  # it outlives this terminal
            try:
                subprocess.Popen([pythonw, launcher, "autotrade", "run"], creationflags=flags, close_fds=True, cwd=DIR,
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                break
            except PermissionError:
                continue
        for _ in range(20):
            if runner_on():
                break
            time.sleep(1)
    if not runner_on():
        print("The runner did not start. Run \"mt5 autotrade run\" to see why.")
        return 1
    print("Installed and started: a check one minute after each candle close of your active Claude strategies.")
    at, ids = next_check()
    if at:
        print(f"First check at {time.strftime('%H:%M', time.localtime(at))}, for: {','.join(ids)}")
    print("""It starts by itself each time you log in to Windows. Keep it trading:
  - The computer must stay on and awake: Settings > System > Power, sleep: Never.
  - Do not sign out of Windows. On a VPS, close the Remote Desktop window (disconnect) instead.
  - After a restart, Windows must be logged in again before MT5 and the runner start. On a VPS, log in
    once, or set up automatic logon (Microsoft's Autologon tool).""")
    why = not_ready()
    if why:
        print(f"NOTE: no check will run yet, because {why}")
    print("""
Next:
  mt5 status       is it running, and what did the last check do
  /mt5:report 3    in Claude Code, in a few days: results from your broker
  mt5 stop         emergency stop (mt5 resume to undo)""")
    return 0


def uninstall_runner():
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, RUN_NAME)
    except OSError:
        pass
    end_runner()
    print("Removed: no more checks. Open positions are not touched. To start again: mt5 autotrade install")
    return 0


def emergency(stop):
    paths = [STOP, os.path.join(robots.common_files(), "STOP")]  # the second is for the robots' Guard
    for path in paths:
        if stop:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            open(path, "w").close()
        elif os.path.exists(path):
            os.remove(path)
    if stop:
        log("EMERGENCY STOP on: no new orders and no checks until 'mt5 resume'.")
        print("""Robots in MT5 open nothing new either; they still manage their open trades.
Open positions are NOT closed: they keep their stop loss and take profit at the broker.
To close them: ask Claude in Claude Code ("close all my positions"), or close them in MT5.
To undo the stop: mt5 resume""")
    else:
        log("Emergency stop removed.")
        print("Checks start again at the next interval (or now: mt5 autotrade once).")
    return 0


def status():
    def row(name, value):
        print(f"{name:<24} {value}")
    names = ",".join(m["id"] for m in strategies.claude_working())
    if not on("unattended_trading"):
        row("UNATTENDED TRADING", "OFF: nothing trades on its own (trades you confirm in a chat still work)")
    elif names:
        row("UNATTENDED TRADING", "ON: active Claude strategies are checked one minute after each of their candle closes")
    else:
        row("UNATTENDED TRADING", "ON, but no Claude strategy is active (mt5 strategy list)")
    for name in ("allow_trading", "allow_live", "max_daily_loss_percent", "max_open_positions", "max_volume", "max_orders_per_day"):
        row(name, robots.setting(name, "(default)"))
    print("--- strategies:")
    strategies.main(["list"])
    print("--- robots:")
    robots.status()
    active = runner_on()
    row("emergency stop", "ON (mt5 resume)" if os.path.exists(STOP) else "off")
    row("runner", ("running" if active else "not running") + ("" if installed() else " (not installed: mt5 autotrade install)"))
    row("MT5", "running" if mt5_running() else "not running")
    if active and os.path.exists(os.path.join(DIR, "next-check")):
        with open(os.path.join(DIR, "next-check")) as f:
            row("next check", f.read().strip())
    print(f"--- today's log ({log_path()}), last lines:")
    if os.path.exists(log_path()):
        with open(log_path(), encoding="utf-8", errors="replace") as f:
            print("".join(collections.deque(f, 20)).rstrip())
    else:
        print("(empty)")
    print("---")
    why = not_ready()
    if why:
        print(f"Next step: {why}")
    elif not active:
        print("Next step: everything is ready. Try one check: mt5 autotrade once. Then keep it running: mt5 autotrade install")
    elif not mt5_running():
        print("Next step: MT5 is not running; the next check starts it (or now: mt5 start).")
    else:
        print("All set: your active strategies are checked one minute after each of their candle closes. Results: /mt5:report in Claude Code.")
    return 0


CODES = re.compile(r"\b(DAILY_LOSS_LIMIT|POSITION_LIMIT|DAILY_LIMIT|VOLUME_LIMIT|STOPPED|MARKET_CLOSED|NO_MONEY|OUTCOME_UNKNOWN|ORDER_REJECTED|"
                   r"MT5_NOT_CONNECTED|NOT_LOGGED_IN|AUTOTRADING_DISABLED|SYMBOL_BUSY|STRATEGY_[A-Z_]+|NOT_YOURS|ROBOT_NOT_LOADED)\b")


def summary(days):
    lines, files = [], 0
    for back in range(days - 1, -1, -1):
        path = log_path(datetime.date.today() - datetime.timedelta(days=back))
        if os.path.exists(path):
            files += 1
            with open(path, encoding="utf-8", errors="replace") as f:
                lines += f.read().splitlines()
    print(f"period: last {days} day(s), logs: {files} file(s) in {LOGS}")
    if files:
        started = [x for x in lines if " check started" in x]
        ended = [x for x in lines if "check finished (exit" in x]
        good = sum("(exit 0)" in x for x in ended)
        print(f"checks started:   {len(started)}\nchecks ok:        {good}\nchecks failed:    {len(ended) - good}")
        print(f"last check:       {started[-1][:19] if started else ''}")
        for title, found in (("skipped, by reason:", [x[20:] for x in lines if re.search("no check|skipped", x)]),
                             ("limits and errors met (count):", [code for x in lines for code in CODES.findall(x)])):
            print(title)
            for text, count in sorted(collections.Counter(found).items()):
                print(f"  {count:>7} {text}")
        print("claude errors (login, usage limit...):")
        for x in [x for x in lines if re.search("not logged in|please run /login|usage limit|rate limit|authentication|invalid api key", x, re.I)][-3:]:
            print("  " + x)
    print(f"emergency stop:   {'ON (mt5 resume)' if os.path.exists(STOP) else 'off'}")
    print(f"service:          {'active' if runner_on() else 'inactive'}")
    print(f"MT5:              {'running' if mt5_running() else 'not running'}")
    return 0


def set_algo_trading(data):
    """Algo Trading on in MT5's settings (MT5 closed), keeping every other line."""
    path = os.path.join(data, "config", "common.ini")
    lines = robots.read_utf16(path).lstrip("\ufeff").replace("\r", "").rstrip("\n").split("\n") if os.path.exists(path) else []
    want = {"Enabled": "1", "AllowLiveTrading": "1"}
    at = next((i for i, x in enumerate(lines) if x.strip() == "[Experts]"), None)
    if at is None:
        at = len(lines)
        lines.append("[Experts]")
    end = next((i for i in range(at + 1, len(lines)) if lines[i].startswith("[")), len(lines))
    body = [x for x in lines[at + 1:end] if x.split("=", 1)[0] not in want]
    lines[at + 1:end] = body + [f"{k}={v}" for k, v in want.items()]
    with open(path, "w", encoding="utf-16", newline="\r\n") as f:
        f.write("\n".join(lines) + "\n")


def login():
    found = winmt5.installed()
    if not found:
        print("MT5 is not installed yet. Run \"mt5 install\" first, then \"mt5 login\" again.")
        return 1
    exe = found[0]
    if len(found) > 1:
        print("This computer has several MT5. Which one should Claude use?")
        for i, path in enumerate(found, 1):
            print(f"  {i}. {os.path.dirname(path)}")
        pick = input("Number: ").strip()
        if not pick.isdigit() or not 1 <= int(pick) <= len(found):
            print("Stopped: no such number.")
            return 1
        exe = found[int(pick) - 1]
    winmt5.choose(exe)
    if not winmt5.pids(exe):
        winmt5.start(exe)
    print("""
MT5 is open on your screen. In MT5 (not here):
  1. New MT5 only, if it does not know your broker: File > Open an Account, type your broker's name,
     "Find your company", then Cancel.
  2. File > Login to Trade Account: account number, password, and the server exactly as your broker
     shows it. Tick "Save password". Demo servers usually say Demo or Trial.
Your password goes only to MT5: never type it here or in a Claude chat.
""")
    input("Press Enter when the account is logged in (its number shows in MT5's title). ")
    print("Checking...")
    before = wait_login(2)
    if not before:
        print("MT5 is not logged in yet, or a window inside it waits for an answer. Close that window, log in, then run mt5 login again.")
        return 1
    account, _, kind, server = before.split(" ", 3)
    print(f"Logged in: account {account} on {server} ({kind}).")
    print("Restarting MT5 with Algo Trading on, to check that it logs in again by itself (up to 2 minutes)...")
    data = winmt5.data_folder(exe)
    winmt5.stop(exe)
    set_algo_trading(data)
    winmt5.start(exe)
    after = wait_login(12)
    if not after or after.split(" ")[0] != account:
        print("MT5 did not log in by itself after the restart. Log in again in MT5 with \"Save password\" ticked, then run mt5 login again.")
        return 1
    print("It does: MT5 keeps the password itself and logs in again by itself after a restart.")
    print("Algo Trading: " + ("on." if after.split(" ")[1] == "1" else "OFF. Click the Algo Trading button in MT5's toolbar (green = on)."))
    print("\nNext: restart Claude Code (/exit, then claude), then type:  /mt5:status")
    return 0


def wait_login(tries):
    for _ in range(tries):
        answer = ask_mt5(ACCOUNT_CODE)
        if answer:
            return answer
        time.sleep(10)
    return ""


def link(quiet=False):
    """Puts the mt5 command in the plugin's bin folder, on the user's PATH. It runs the newest copy
    of the plugin (launcher.py). quiet (each Claude Code start): only refreshes it."""
    os.makedirs(DIR, exist_ok=True)
    with open(os.path.join(DIR, "plugin-root"), "w", encoding="utf-8") as f:
        f.write(ROOT + "\n")
    if quiet and not os.path.exists(os.path.join(BIN, "mt5.cmd")):
        return 0
    os.makedirs(BIN, exist_ok=True)
    shutil.copyfile(os.path.join(HERE, "launcher.py"), os.path.join(BIN, "mt5.py"))
    with open(os.path.join(BIN, "mt5.cmd"), "w", newline="\r\n") as f:
        f.write('@"%~dp0..\\python\\python.exe" "%~dp0mt5.py" %*\n')
    if quiet:
        return 0
    import winreg
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
        try:
            path, kind = winreg.QueryValueEx(key, "Path")
        except OSError:
            path, kind = "", winreg.REG_EXPAND_SZ
        if not any(p and winmt5.same(os.path.expandvars(p), BIN) for p in path.split(";")):
            winreg.SetValueEx(key, "Path", 0, kind, (path.rstrip(";") + ";" if path else "") + BIN)
            import ctypes  # tell Windows, so that new terminals see it
            ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x1A, 0, "Environment", 2, 5000, None)
            print("The mt5 command is ready. Open a new terminal so that it is found.")
        else:
            print(f"The mt5 command is ready: {os.path.join(BIN, 'mt5.cmd')}")
    return 0


def main(args):
    os.makedirs(LOGS, exist_ok=True)
    cmd, rest = (args[0], args[1:]) if args else ("help", [])
    if cmd == "autotrade":
        cmd, rest = (f"autotrade {rest[0]}" if rest else "help"), rest[1:]
    days = int(rest[0]) if rest and rest[0].isdigit() and 1 <= int(rest[0]) <= 90 else 1
    if cmd == "install":
        return subprocess.call(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", os.path.join(ROOT, "setup", "install-windows.ps1")])
    if cmd == "start":
        exe = winmt5.terminal()
        if not exe:
            print("MT5 is not installed yet: run \"mt5 install\" first.")
            return 1
        winmt5.start(exe)
        print("MT5 is starting; it is ready in about a minute. If it does not log in by itself, run \"mt5 login\".")
        return 0
    if cmd in ("strategy", "strategies"):
        return strategies.main(rest)
    if cmd in ("robots", "robot"):
        return robots.main(rest)
    if cmd == "autotrade once":
        code = check(show=True)
        print(ONCE.get(code, FAILED))
        return code
    simple = {"login": login, "autotrade run": run, "autotrade install": install_runner, "autotrade uninstall": uninstall_runner,
              "stop": lambda: emergency(True), "resume": lambda: emergency(False), "status": status, "autotrade status": status,
              "summary": lambda: summary(days), "autotrade summary": lambda: summary(days), "link": lambda: link("--quiet" in rest),
              "where": lambda: print(ROOT), "screen": lambda: print("MT5 is on this computer's own screen. On a VPS, connect with Remote Desktop.")}
    if cmd in simple:
        return simple[cmd]() or 0
    if cmd in ("help", "-h", "--help"):
        print(__doc__.strip())
        return 0
    print(f"mt5: unknown command '{cmd}'. 'mt5 help' lists them.", file=sys.stderr)
    return 2


if __name__ == "__main__":
    if sys.stdout:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    try:
        sys.exit(main(sys.argv[1:]))
    except library.LibraryError as err:
        print(f"{err.code}: {err.message}")
        sys.exit(1)
    except (KeyboardInterrupt, EOFError):
        print("\nStopped.")
        sys.exit(130)
