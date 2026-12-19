"""What GitHub's Windows machine checks (.github/workflows/test.yml): the plugin as a user gets it,
with the real MT5, but no trade account. Each check's result is also written as an annotation of the
run, readable without a GitHub login.

    python tests/ci_checks.py unit | install | mt5 | confirm | claude
"""
import glob
import json
import os
import shutil
import subprocess
import sys
import time
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PLUGIN = ROOT / "plugins" / "mt5"
failed = []


def say(ok, title, text=""):
    text = text.strip()[-9000:]
    print(f"{'OK  ' if ok else 'FAIL'} {title}\n{text}\n", flush=True)
    escaped = text.replace("%", "%25").replace("\r", "").replace("\n", "%0A")
    print(f"::{'notice' if ok else 'error'} title={title}::{escaped or 'ok'}", flush=True)
    if not ok:
        failed.append(title)


def run(args, timeout=600, **more):
    try:
        out = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout, encoding="utf-8", errors="replace", **more)
        return out.returncode, out.stdout
    except subprocess.TimeoutExpired as err:
        return -1, f"no answer in {timeout} s: {err.output}"
    except OSError as err:
        return -1, str(err)


def unit():
    code, out = run([sys.executable, "-m", "unittest", "discover", "-s", "tests"], cwd=ROOT, timeout=900, env=dict(os.environ, PYTHONUTF8="1"))
    say(code == 0, "unit tests", out)


def install():
    script = ["powershell", "-ExecutionPolicy", "Bypass", "-File", str(PLUGIN / "setup" / "install-windows.ps1")]
    code, out = run(script, timeout=1200)
    say(code == 0, "install-windows.ps1", out)
    started = time.time()
    code, out = run(script, timeout=600)
    say(code == 0 and "Installing (Windows" not in out, "install-windows.ps1 again", f"{time.time() - started:.0f} s\n{out}")


def terminal_folder():
    found = glob.glob(os.path.join(os.environ["ProgramFiles"], "*", "terminal64.exe"))
    return os.path.dirname(found[0]) if found else None


def server(steps):
    """Tool calls to the server, started as on a user's computer: [(text, is error), ...]."""
    messages = [{"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "ci", "version": "0"}}}]
    messages += [{"jsonrpc": "2.0", "id": i, "method": "tools/call", "params": {"name": n, "arguments": a}} for i, (n, a) in enumerate(steps, 1)]
    code, out = run(["cmd", "/c", str(PLUGIN / "scripts" / "run-server.cmd")], input="".join(json.dumps(m) + "\n" for m in messages), timeout=300)
    replies = []
    for line in out.splitlines():
        try:
            replies.append(json.loads(line))
        except ValueError:
            print("not JSON:", line)
    return [(r["result"]["content"][0]["text"], r["result"].get("isError", False)) for r in replies[1:]]


def mt5():
    folder = terminal_folder()
    if not folder:
        return say(False, "MT5 is installed")
    subprocess.Popen([os.path.join(folder, "terminal64.exe")])
    time.sleep(60)
    answers = server([("terminal_status", {}), ("trading_settings", {}), ("save_strategy", {"id": "ci-robot", "text": "Test", "executor": "robot", "symbols": ["EURUSD"]}),
                      ("set_strategy_status", {"id": "ci-robot", "status": "active"})])
    say(len(answers) == 4, "the server answers", "\n\n".join(t[:700] for t, _ in answers))
    if len(answers) == 4:
        status = answers[0][0]
        say("SETUP_NEEDED" not in status and "MT5_LIBRARY_MISSING" not in status and "INTERNAL_ERROR" not in status, "the server reaches MT5's library", status)
        say(answers[3][0].startswith("NOT_ON_WINDOWS_YET"), "no unattended trading on Windows yet", answers[3][0])
    say(Path(os.environ["USERPROFILE"], ".mt5-autotrade", "strategies", "ci-robot").is_dir(), "strategies are in the user's folder")

    # MT5's data folder is not its install folder on Windows: origin.txt says whose it is.
    data = None
    for origin in glob.glob(os.path.join(os.environ["APPDATA"], "MetaQuotes", "Terminal", "*", "origin.txt")):
        if folder.lower() in Path(origin).read_bytes().decode("utf-16", "replace").lower():
            data = os.path.dirname(origin)
    say(bool(data), "MT5's data folder", str(data))
    if not data:
        return
    sys.path.insert(0, str(PLUGIN / "server"))
    sys.path.insert(0, str(ROOT / "tests"))
    import library
    import robots
    import mt5_server
    from test_server import ROBOT
    terminal = types.SimpleNamespace(path=folder, data_path=data, commondata_path=os.path.join(os.environ["APPDATA"], "MetaQuotes", "Terminal", "Common"))
    meta = library.save(os.path.join(os.environ["TEMP"], "ci-lib"), "ci-robot", text="Test", executor="robot", symbols=["EURUSD"])
    meta = library.get(os.path.join(os.environ["TEMP"], "ci-lib"), "ci-robot")
    meta.setdefault("robot", {})
    for title, code, good in [("MetaEditor compiles a robot", ROBOT, True), ("MetaEditor's errors are read", ROBOT + "\nint oops = ;\n", False)]:
        try:
            result = robots.compile_robot(terminal, meta, code, mt5_server.Settings())
            say(result["ok"] is good and bool(result["errors"]) is not good, title, json.dumps(result, indent=1))
        except Exception as err:
            say(False, title, repr(err))
    _, _, tester = robots.paths(terminal)
    robots.make_tester(folder, tester)
    say(os.path.exists(os.path.join(tester, "metatester64.exe")), "the tester copy", tester + "\n" + "\n".join(os.listdir(tester)))


def confirm():
    bash = os.path.join(os.environ["ProgramFiles"], "Git", "bin", "bash.exe")
    event = json.dumps({"tool_name": "mcp__plugin_mt5_mt5__place_market_order", "tool_input": {"symbol": "EURUSD", "side": "buy", "volume": 0.01, "stop_loss": 1.0}})
    command = json.loads((PLUGIN / "hooks" / "hooks.json").read_text())["hooks"]["PreToolUse"][0]["hooks"][0]["command"].replace("${CLAUDE_PLUGIN_ROOT}", str(PLUGIN))
    code, out = run([bash, "-c", command], input=event, timeout=60)
    say(code == 0 and '"ask"' in out, "the question before a trade (Git Bash)", f"exit {code}\n{out}")
    # Its Python missing: the hook must fail, so that Claude Code blocks the trade.
    code, out = run([bash, "-c", command], input=event, timeout=60, env=dict(os.environ, LOCALAPPDATA="C:\\nowhere"))
    say(code not in (0, -1) and '"allow"' not in out, "no Python: the question fails, it does not let the trade go", f"exit {code}\n{out}")


def claude():
    plain = {k: v for k, v in os.environ.items() if k.upper() != "PSMODULEPATH"}  # GitHub's steps run in PowerShell 7
    code, out = run(["powershell", "-ExecutionPolicy", "Bypass", "-Command", "irm https://claude.ai/install.ps1 | iex"], timeout=600, env=plain)
    exe = shutil.which("claude") or os.path.join(os.environ["USERPROFILE"], ".local", "bin", "claude.exe")
    say(os.path.exists(exe), "Claude Code installs", out)
    if not os.path.exists(exe):
        return
    print(run([exe, "--version"])[1])
    home = Path(os.environ["RUNNER_TEMP"], "a folder with spaces")
    shutil.copytree(ROOT, home / "mt5-autopilot", ignore=shutil.ignore_patterns(".git"))
    work = home / "work"
    work.mkdir()
    env = dict(os.environ, CLAUDE_CONFIG_DIR=str(home / "config"))
    (home / "config").mkdir()
    trust = {"hasTrustDialogAccepted": True, "hasCompletedProjectOnboarding": True}
    (home / "config" / ".claude.json").write_text(json.dumps({"hasCompletedOnboarding": True, "projects": {p: trust for p in (str(work), work.as_posix())}}))
    market = json.loads((ROOT / ".claude-plugin" / "marketplace.json").read_text())["name"]
    for title, args in [("marketplace add", ["plugin", "marketplace", "add", str(home / "mt5-autopilot")]), ("plugin install", ["plugin", "install", f"mt5@{market}"])]:
        code, out = run([exe, *args], cwd=work, env=env, timeout=180)
        say(code == 0, title, out)
    code, out = run([exe, "mcp", "list"], cwd=work, env=env, timeout=180)
    say("mt5" in out and "Connected" in out, "Claude Code starts the plugin's server", out)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    {"unit": unit, "install": install, "mt5": mt5, "confirm": confirm, "claude": claude}[sys.argv[1]]()
    sys.exit(1 if failed else 0)
