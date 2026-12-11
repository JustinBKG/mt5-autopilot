"""Robots inside MT5, from the terminal (Linux python3): the mt5 command and the runner use it.

    robots.py              the working robots, and whether MT5 has them loaded
    robots.py apply        make MT5 run exactly the working robots: write the plugin's chart profile
                           and start settings, then restart MT5 (about 2 minutes) if they changed
    robots.py apply --if-changed   the same, but do nothing when nothing changed (the runner)

A working robot: a strategy with executor robot, status active or finishing, put live (its
backtested .ex5 frozen in MQL5/Experts/ClaudeMT5/live). Robots run only while the plugin's
allow_trading and unattended_trading settings are on. MT5 opens the plugin's profile
"ClaudeRobots": one chart per robot, on the strategy's first symbol and timeframe.
"""
import fcntl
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

BASE = library.base_dir()
PREFIX = os.environ.get("MT5_WINEPREFIX") or os.path.expanduser("~/.mt5")
SETTINGS = os.path.join(os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude"), "settings.json")
PROFILE = "ClaudeRobots"
START_INI = "claude-start.ini"
APPLIED = os.path.join(BASE, "robots-applied")
USER_PROFILE = os.path.join(BASE, "user-profile")
PERIODS = {"M1": (0, 1), "M5": (0, 5), "M15": (0, 15), "M30": (0, 30), "H1": (1, 1), "H4": (1, 4), "D1": (2, 1)}


def mt5_folder():
    found = [p for depth in ("*", "*/*", "*/*/*") for p in glob.glob(os.path.join(PREFIX, "drive_c", depth, "terminal64.exe"))
             if " Tester" not in p]
    return os.path.dirname(sorted(found)[0]) if found else None


def windows(path):
    rel = os.path.relpath(path, os.path.join(PREFIX, "drive_c"))
    return "C:\\" + rel.replace("/", "\\")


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


def restart_mt5(folder):
    pattern = "MetaTrader 5.terminal64\\.exe"
    subprocess.run(["pkill", "-f", pattern], check=False)
    for _ in range(20):
        if subprocess.run(["pgrep", "-f", pattern], capture_output=True).returncode != 0:
            break
        time.sleep(1)
    else:
        subprocess.run(["pkill", "-9", "-f", pattern], check=False)
    return subprocess.run(["bash", os.path.join(HERE, "..", "setup", "start-mt5.sh")], capture_output=True, text=True).returncode


def journal_lines(folder):
    """MT5's journal of today since its last start."""
    path = os.path.join(folder, "logs", time.strftime("%Y%m%d") + ".log")
    if not os.path.exists(path):
        return []
    lines = read_utf16(path).splitlines()
    starts = [i for i, line in enumerate(lines) if re.search(r"\tTerminal\tMetaTrader 5 .* started", line)]
    return lines[starts[-1]:] if starts else lines


def loaded(folder, sid):
    state = None
    for line in journal_lines(folder):
        if re.search(r"expert " + re.escape(sid) + r" \(.*\) loaded successfully", line):
            state = True
        elif re.search(r"expert " + re.escape(sid) + r" \(.*\) removed", line):
            state = False
    return state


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
    robots, why = wanted(folder)
    sig = signature(robots)
    before = open(APPLIED).read().strip() if os.path.exists(APPLIED) else "none"
    if only_if_changed and sig == before:
        return 0
    os.makedirs(BASE, exist_ok=True)
    with open(os.path.join(BASE, "run.lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)  # never in the middle of a Claude check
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


if __name__ == "__main__":
    args = sys.argv[1:]
    if not args:
        sys.exit(status())
    if args[0] == "apply":
        sys.exit(apply("--if-changed" in args))
    print(__doc__.strip().split("\n\n")[1])
    sys.exit(2)
