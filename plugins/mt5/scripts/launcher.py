"""The mt5 command on Windows: "mt5 link" copies this file to %LOCALAPPDATA%\\mt5-autopilot\\bin\\mt5.py.

It runs the newest copy of the plugin: the folder Claude Code last started it from, or a newer
version installed since. For the background runner it also starts the runner again when it crashed,
or as the new version after a plugin update.
"""
import glob
import os
import re
import subprocess
import sys
import time

USER = os.environ["USERPROFILE"] if os.name == "nt" else os.path.expanduser("~")
UPDATED = 75


def newest():
    roots = []
    try:
        with open(os.path.join(os.environ.get("MT5_AUTOTRADE_DIR") or os.path.join(USER, ".mt5-autotrade"), "plugin-root"), encoding="utf-8") as f:
            roots.append(f.read().strip())
    except OSError:
        pass
    for base in (os.path.join(USER, ".claude", "plugins"), os.path.join(USER, ".local", "share", "bcode", "plugins")):
        roots += [os.path.dirname(os.path.dirname(p)) for p in glob.glob(os.path.join(base, "**", "mt5", "**", "scripts", "mt5_windows.py"), recursive=True)]
    best, best_version = None, ()
    for root in roots:
        try:
            with open(os.path.join(root, ".claude-plugin", "plugin.json"), encoding="utf-8") as f:
                version = tuple(int(n) for n in re.findall(r"\d+", re.search(r'"version":\s*"([^"]*)"', f.read()).group(1)))
        except (OSError, AttributeError):
            continue
        # Strictly newer only: on a tie the recorded folder (read first) stays.
        if os.path.exists(os.path.join(root, "scripts", "mt5_windows.py")) and (best is None or version > best_version):
            best, best_version = root, version
    return best


def main():
    background = sys.argv[1:3] == ["autotrade", "run"]
    while True:
        root = newest()
        if not root:
            print("mt5: the plugin was not found. In Claude Code: /plugin install mt5@bonkoungou, then /mt5:setup.", file=sys.stderr)
            return 1
        code = subprocess.call([sys.executable, os.path.join(root, "scripts", "mt5_windows.py"), *sys.argv[1:]],
                               env=dict(os.environ, MT5_LAUNCHER_PID=str(os.getpid())))
        if not background or code in (0, 130):
            return code
        if code != UPDATED:
            time.sleep(60)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
