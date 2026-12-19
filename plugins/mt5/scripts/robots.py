"""Robots inside MT5, from the terminal (Linux python3): the mt5 command and the runner use it.

    robots.py              the working robots, and whether MT5 has them loaded
    robots.py apply        make MT5 run exactly the working robots: write the plugin's chart profile
                           and start settings, then restart MT5 (about 2 minutes) if they changed
    robots.py apply --if-changed   the same, but do nothing when nothing changed (the runner)
    robots.py summary [days]       what each robot did in the last days (default 1), for /mt5:report
    robots.py watch                the runner's supervision: start MT5 if robots should run and it
                                   does not; reload robots missing from MT5 (at most once an hour)

A working robot: a strategy with executor robot, status active or finishing, put live (its
backtested .ex5 frozen in MQL5/Experts/ClaudeMT5/live). Robots run only while the plugin's
allow_trading and unattended_trading settings are on. MT5 opens the plugin's profile
"ClaudeRobots": one chart per robot, on the strategy's first symbol and timeframe.
"""
import glob
import json
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "server"))
import library  # noqa: E402
if library.WINDOWS:
    import msvcrt
    import winmt5
else:
    import fcntl

BASE = library.base_dir()
PREFIX = os.environ.get("MT5_WINEPREFIX") or os.path.expanduser("~/.mt5")
SETTINGS = os.path.join(os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude"), "settings.json")
PROFILE = "ClaudeRobots"
START_INI = "claude-start.ini"
APPLIED = os.path.join(BASE, "robots-applied")
USER_PROFILE = os.path.join(BASE, "user-profile")
PERIODS = {"M1": (0, 1), "M5": (0, 5), "M15": (0, 15), "M30": (0, 30), "H1": (1, 1), "H4": (1, 4), "D1": (2, 1)}


def lock(f, wait=True):
    """Holds an open file (mode a+) as a lock until it is closed. Without wait: False when another has it."""
    if not library.WINDOWS:
        try:
            fcntl.flock(f, fcntl.LOCK_EX if wait else fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except BlockingIOError:
            return False
    while True:
        try:
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            return True
        except OSError:
            if not wait:
                return False
            time.sleep(1)


def mt5_folder():
    """Where MT5 keeps its settings, logs and MQL5: its own folder in Wine, its data folder on Windows."""
    if library.WINDOWS:
        exe = winmt5.terminal()
        return winmt5.data_folder(exe) if exe else None
    found = [p for depth in ("*", "*/*", "*/*/*") for p in glob.glob(os.path.join(PREFIX, "drive_c", depth, "terminal64.exe"))
             if " Tester" not in p]
    return os.path.dirname(sorted(found)[0]) if found else None


def setting(name, default):
    try:
        configs = json.load(open(SETTINGS)).get("pluginConfigs", {})
    except (OSError, ValueError):
        return default
    for key, value in configs.items():
        if key.split("@")[0] == "mt5" and name in (value.get("options") or {}):
            return value["options"][name]
    return default


def on(value):
    return str(value).strip().lower() in ("1", "true", "yes", "on")


def wanted(folder):
    """The robots MT5 should run now, and why none if so."""
    if not (on(setting("allow_trading", False)) and on(setting("unattended_trading", False))):
        return [], "allow_trading and unattended_trading must both be on (/plugin -> mt5 -> configure)"
    out = []
    for meta in library.working_robots(BASE):
        if os.path.exists(os.path.join(folder, "MQL5", "Experts", "ClaudeMT5", "live", meta["id"] + ".ex5")):
            out.append(meta)
    return out, None


def common_files():
    """MT5's common folder (shared by all terminals), where the Guard's flags are."""
    if library.WINDOWS:
        return os.path.join(os.environ["APPDATA"], "MetaQuotes", "Terminal", "Common", "Files", "ClaudeMT5")
    user = os.environ.get("USER") or os.path.basename(os.path.expanduser("~"))
    return os.path.join(PREFIX, "drive_c", "users", user, "AppData", "Roaming", "MetaQuotes", "Terminal", "Common", "Files", "ClaudeMT5")


def settle_finished():
    """Finishing robots that reported all their trades closed take their next status (paused or
    retired); apply then takes them out of MT5. Returns lines to log."""
    out = []
    folder = common_files()
    for meta in library.load_all(BASE):
        done = os.path.join(folder, meta["id"] + ".finished")
        if meta["executor"] != "robot" or not os.path.exists(done):
            continue
        status = library.finish(BASE, meta["id"])
        for name in (done, os.path.join(folder, meta["id"] + ".finishing")):
            if os.path.exists(name):
                os.remove(name)
        if status:
            out.append(f"{meta['id']} finished its open trades: it is {status} now, and leaves MT5.")
    return out


def signature(robots):
    return " ".join(sorted(f"{m['id']}:v{m['live']['robot_version']}" for m in robots)) or "none"


def chart(meta):
    ptype, psize = PERIODS.get(meta["timeframe"], (1, 1))
    return "\n".join([
        "<chart>", "id=0", f"symbol={meta['symbols'][0]}", f"period_type={ptype}", f"period_size={psize}",
        "mode=1", "scale=8", "grid=0", "shift=1", "windows_total=1",
        "<window>", "height=100.000000", "objects=0",
        "<indicator>", "name=Main", "path=", "apply=1", "show_data=1", "expertmode=0", "fixed_height=-1", "</indicator>",
        "</window>",
        "<expert>", f"name={meta['id']}", f"path=Experts\\ClaudeMT5\\live\\{meta['id']}.ex5", "expertmode=1", "<inputs>", "</inputs>", "</expert>",
        "</chart>", "",
    ])


def read_utf16(path):
    raw = open(path, "rb").read()
    return raw.decode("utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8", errors="replace")


def write_files(folder, robots):
    """The profile's charts and the start settings MT5 is started with (start-mt5.sh uses them)."""
    charts = os.path.join(folder, "MQL5", "Profiles", "Charts", PROFILE)
    os.makedirs(charts, exist_ok=True)
    for old in glob.glob(os.path.join(charts, "*")):
        os.remove(old)
    for i, meta in enumerate(robots, 1):
        with open(os.path.join(charts, f"chart{i:02d}.chr"), "w", encoding="utf-16", newline="\r\n") as f:
            f.write(chart(meta))
    # The user's own profile, to give it back when no robot runs.
    try:
        last = re.search(r"ProfileLast=(.*)", read_utf16(os.path.join(folder, "Config", "common.ini")))
        if last and last.group(1).strip() != PROFILE:
            with open(USER_PROFILE, "w") as f:
                f.write(last.group(1).strip())
    except OSError:
        pass
    if robots:
        lines = ["[Experts]", "Enabled=1", "AllowLiveTrading=1", "[Charts]", f"ProfileLast={PROFILE}"]
    else:
        user = open(USER_PROFILE).read().strip() if os.path.exists(USER_PROFILE) else "Default"
        lines = ["[Charts]", f"ProfileLast={user}"]
    with open(os.path.join(folder, START_INI), "w", encoding="ascii", newline="\r\n") as f:
        f.write("\n".join(lines) + "\n")


def start_mt5():
    if library.WINDOWS:
        winmt5.start(winmt5.terminal())
        return 0
    return subprocess.run(["bash", os.path.join(HERE, "..", "setup", "start-mt5.sh")], capture_output=True, text=True).returncode


def restart_mt5(folder):
    # Closed properly (like File > Exit), so MT5 saves its settings; killed only if it hangs.
    if library.WINDOWS:
        winmt5.stop(winmt5.terminal())
    else:
        subprocess.run(["bash", os.path.join(HERE, "..", "setup", "stop-mt5.sh")], check=False)
    return start_mt5()


START = re.compile(r"\t(\d\d:\d\d:\d\d)\.\d+\tTerminal\tMetaTrader 5 .* started")


def last_session(folder):
    """MT5's journal since its last start, and when that was (seconds since 1970, or None). The
    journal has one file a day and MT5 runs for days: go back to the day it started."""
    today, after = time.strftime("%Y%m%d"), []
    for path in sorted(glob.glob(os.path.join(folder, "logs", "[0-9]*.log")), reverse=True):
        day = os.path.basename(path)[:-4]
        if not re.fullmatch(r"\d{8}", day) or day > today:
            continue
        lines = read_utf16(path).splitlines()
        for i in range(len(lines) - 1, -1, -1):
            match = START.search(lines[i])
            if match:
                return lines[i:] + after, time.mktime(time.strptime(day + match.group(1), "%Y%m%d%H:%M:%S"))
        after = lines + after
    return after, None


def loaded(folder, sid):
    state = None
    for line in last_session(folder)[0]:
        if re.search(r"expert " + re.escape(sid) + r" \(.*\) loaded successfully", line):
            state = True
        elif re.search(r"expert " + re.escape(sid) + r" \(.*\) removed", line):
            state = False
    return state


def log_files(folder, sub, days):
    """MT5's daily logs (sub: "logs" for the journal, "MQL5/logs" for what robots print), oldest first."""
    out = []
    for back in range(days - 1, -1, -1):
        path = os.path.join(folder, sub, time.strftime("%Y%m%d", time.localtime(time.time() - back * 86400)) + ".log")
        if os.path.exists(path):
            out.append(path)
    return out


PROBLEM = re.compile(r"critical error|array out of range|zero divide|invalid pointer|initialization failed|OnInit .*failed|cannot load", re.I)


def activity(folder, sid, days):
    """What a robot printed and what MT5's journal says about it, over the last days."""
    counts, problems, journal = {}, [], {"loaded": 0, "removed": 0}
    for path in log_files(folder, os.path.join("MQL5", "logs"), days):
        for line in read_utf16(path).splitlines():
            if f"\t{sid} (" not in line:
                continue
            match = re.search(r"ClaudeMT5 (OPENED|CLOSED|REFUSED [A-Z_]+)", line)
            if match:
                key = match.group(1).lower()
                counts[key] = counts.get(key, 0) + 1
            elif PROBLEM.search(line):
                problems.append(line.split("\t")[-1].strip()[:160])
    for path in log_files(folder, "logs", days):
        for line in read_utf16(path).splitlines():
            if re.search(r"expert " + re.escape(sid) + r" \(.*\) loaded successfully", line):
                journal["loaded"] += 1
            elif re.search(r"expert " + re.escape(sid) + r" \(.*\) removed", line) or (sid in line and PROBLEM.search(line)):
                if "removed" in line:
                    journal["removed"] += 1
                else:
                    problems.append(line.split("\t")[-1].strip()[:160])
    return counts, problems[-5:], journal


def started_ago(folder):
    """Seconds since MT5 last started (by its journal); a large number if unknown."""
    started = last_session(folder)[1]
    return 10 ** 6 if started is None else time.time() - started


def missing(folder, robots):
    """Robots that should run but MT5 has not loaded (only once MT5 had 3 minutes to load them)."""
    if started_ago(folder) < 180:
        return []
    return [m["id"] for m in robots if loaded(folder, m["id"]) is not True]


def mt5_running():
    if library.WINDOWS:
        return bool(winmt5.pids(winmt5.terminal()))
    return subprocess.run(["pgrep", "-f", "MetaTrader 5.terminal64\\.exe"], capture_output=True).returncode == 0


def today_activity(folder, sid):
    path = os.path.join(folder, "MQL5", "logs", time.strftime("%Y%m%d") + ".log")
    counts = {}
    if os.path.exists(path):
        for line in read_utf16(path).splitlines():
            if f"\t{sid} (" in line:
                match = re.search(r"ClaudeMT5 (OPENED|CLOSED|REFUSED [A-Z_]+)", line)
                if match:
                    counts[match.group(1)] = counts.get(match.group(1), 0) + 1
    return counts


def apply(only_if_changed):
    folder = mt5_folder()
    if not folder:
        print("MT5 is not installed: mt5 install")
        return 1
    for line in settle_finished():
        print(line)
    robots, why = wanted(folder)
    sig = signature(robots)
    before = open(APPLIED).read().strip() if os.path.exists(APPLIED) else "none"
    if only_if_changed and sig == before:
        return 0
    os.makedirs(BASE, exist_ok=True)
    with open(os.path.join(BASE, "run.lock"), "a+") as held:
        lock(held)  # never in the middle of a Claude check
        write_files(folder, robots)
        print(f"Robots: {sig if robots else 'none'}" + (f" ({why})" if why else "") + ". Restarting MT5 with them (about 2 minutes)...")
        rc = restart_mt5(folder)
    if rc not in (0,):
        print("MT5 could not be started now (no desktop session yet?); it opens with these robots at its next start.")
    with open(APPLIED, "w") as f:
        f.write(sig + "\n")
    if robots and rc == 0:
        time.sleep(90)
        for meta in robots:
            state = loaded(folder, meta["id"])
            print(f"  {meta['id']}: " + {True: "loaded", False: "removed", None: "not seen in MT5's journal yet (mt5 robots shows it later)"}[state])
    return 0


def summary(days):
    folder = mt5_folder()
    if not folder:
        print("robots: MT5 is not installed")
        return 0
    robots, why = wanted(folder)
    shown = [m for m in library.load_all(BASE) if m["executor"] == "robot" and (m in library.working_robots(BASE) or any(activity(folder, m["id"], days)[0].values()))]
    print(f"robots: {len(library.working_robots(BASE))} active or finishing" + (f"; they do not run now: {why}" if why and library.working_robots(BASE) else ""))
    attention = []
    for meta in shown:
        counts, problems, journal = activity(folder, meta["id"], days)
        state = loaded(folder, meta["id"])
        working = meta in library.working_robots(BASE)
        done = ", ".join(f"{k} {v}" for k, v in sorted(counts.items())) or "no trade activity"
        print(f"  {meta['id']}: {meta['status']}, live v{(meta.get('live') or {}).get('robot_version', '-')}, {','.join(meta['symbols'])} {meta['timeframe']}; "
              f"in MT5 now: {'loaded' if state else 'NOT loaded' if working else 'not running'}; last {days} day(s): {done}; "
              f"loaded {journal['loaded']}x, removed {journal['removed']}x")
        for problem in problems:
            print(f"    problem: {problem}")
        if working and not why and state is not True and mt5_running():
            attention.append(f"{meta['id']} should run but is not loaded in MT5 (the runner reloads it; or: mt5 robots apply)")
        if working and not mt5_running():
            attention.append(f"MT5 is not running, so {meta['id']} is not trading (the runner starts MT5; or: mt5 start)")
        if problems:
            attention.append(f"{meta['id']} printed errors (above): its code may need a fix (/mt5:robot {meta['id']})")
        refused = {k: v for k, v in counts.items() if k.startswith("refused")}
        if refused:
            attention.append(f"{meta['id']} was refused by limits: " + ", ".join(f"{k[8:]} {v}x" for k, v in refused.items()))
    for line in dict.fromkeys(attention):
        print(f"  ATTENTION: {line}")
    return 0


WATCH = os.path.join(BASE, "robots-watch")


def watch():
    """The runner's supervision, every few minutes: robots should run, so MT5 should run with them."""
    folder = mt5_folder()
    if not folder:
        return 0
    robots, _ = wanted(folder)
    if not robots:
        return 0
    if not mt5_running():
        print("MT5 was not running while robots should: starting it.")
        start_mt5()
        return 0
    gone = missing(folder, robots)
    if not gone:
        return 0
    last = os.path.getmtime(WATCH) if os.path.exists(WATCH) else 0
    if time.time() - last < 3600:
        return 0
    with open(WATCH, "w") as f:
        f.write(" ".join(gone) + "\n")
    print(f"ROBOT_NOT_LOADED {' '.join(gone)}: reloading MT5 with its robots (at most once an hour).")
    with open(os.path.join(BASE, "run.lock"), "a+") as held:
        lock(held)
        write_files(folder, robots)
        restart_mt5(folder)
    return 0


def status():
    folder = mt5_folder()
    if not folder:
        print("MT5 is not installed: mt5 install")
        return 1
    robots, why = wanted(folder)
    working = library.working_robots(BASE)
    if not working:
        print("No robot is active. /mt5:robot in Claude Code builds and tests one; /mt5:strategies activates it.")
        return 0
    if why:
        print(f"Robots do not run now: {why}.")
    applied = open(APPLIED).read().strip() if os.path.exists(APPLIED) else "none"
    for meta in working:
        state = loaded(folder, meta["id"])
        activity = ", ".join(f"{k.lower()} {v}" for k, v in today_activity(folder, meta["id"]).items()) or "no trade activity"
        print(f"  {meta['id']:<22} {meta['status'].upper():<10} v{meta['live']['robot_version']:<3} {','.join(meta['symbols']):<16} "
              f"{ {True: 'LOADED in MT5', False: 'removed from MT5', None: 'not loaded'}[state]:<18} today: {activity}")
    if signature(robots) != applied:
        print("MT5 does not run these robots yet: the runner restarts MT5 within a minute, or now: mt5 robots apply")
    return 0


def main(args):
    if not args:
        return status()
    if args[0] == "apply":
        return apply("--if-changed" in args)
    if args[0] == "summary":
        return summary(int(args[1]) if len(args) > 1 and args[1].isdigit() and 1 <= int(args[1]) <= 90 else 1)
    if args[0] == "watch":
        return watch()
    print(__doc__.strip().split("\n\n")[1])
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
