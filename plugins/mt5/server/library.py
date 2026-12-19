"""The strategy library of the mt5 plugin.

    <dir>/strategies/<id>/strategy.json   what the strategy is: executor, status, symbols, limits...
    <dir>/strategies/<id>/strategy.md     its rules, in words (the current version)
    <dir>/strategies/<id>/versions/v<N>.md  every version of the rules, kept
    <dir>/strategies/<id>/robot/v<N>.mq5    a robot strategy's code, every version kept
    <dir>/strategies/<id>/backtests/*.json  its backtest results

<dir> is ~/.mt5-autotrade (MT5_AUTOTRADE_DIR). Standard library only: the plugin's server (Windows
Python in Wine) and the mt5 command (Linux Python) both use this file, so they follow the same rules.

Rules kept here:
  - Each strategy has its own magic number: every order it places carries it, so its trades and
    results are its own, and it only ever manages its own positions.
  - At most one ACTIVE strategy per symbol.
  - Pausing or retiring an active strategy lets it finish: status "finishing", it opens nothing new
    and manages its open positions until they are closed (settle), then takes the new status.
    A strategy activated on the same symbol meanwhile waits for them (symbol_busy).
"""
import datetime
import glob
import json
import os
import re

ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,30}$")
EXECUTORS = ("claude", "robot")
STATUSES = ("draft", "tested", "active", "finishing", "paused", "retired")
TIMEFRAME_MINUTES = {"M1": 1, "M5": 5, "M15": 15, "M30": 30, "H1": 60, "H4": 240, "D1": 1440}
MAGIC_BASE = 26121000          # strategy magic numbers: MAGIC_BASE + 1, + 2, ...
MAGIC_LAST = MAGIC_BASE + 9999
LIMIT_KEYS = {"max_positions": (int, 1, 100), "max_trades_per_day": (int, 1, 500), "risk_percent": (float, 0.01, 100)}


class LibraryError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


# On Windows itself, not Windows Python in Wine (where scripts/run-server gives MT5_LINUX_HOME).
WINDOWS = os.name == "nt" and not os.environ.get("MT5_LINUX_HOME")


def native(path):
    """A Linux path as this Python can open it: under Wine the Linux root is drive Z:."""
    if os.name == "nt" and not WINDOWS and path.startswith("/"):
        return "Z:" + path.replace("/", "\\")
    return path


def base_dir(env=os.environ):
    home = env.get("USERPROFILE", "") if WINDOWS else env.get("MT5_LINUX_HOME") or env.get("HOME") or "~"
    return env.get("MT5_AUTOTRADE_DIR") or (os.path.join(home, ".mt5-autotrade") if WINDOWS else home + "/.mt5-autotrade")


def _strategies(base):
    return os.path.join(native(base), "strategies")


def _now():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _read_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _write(path, text):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


def is_strategy_magic(magic):
    return MAGIC_BASE < magic <= MAGIC_LAST


def load_all(base, with_text=False):
    out = []
    folder = _strategies(base)
    if not os.path.isdir(folder):
        return out
    for sid in sorted(os.listdir(folder)):
        meta_path = os.path.join(folder, sid, "strategy.json")
        if ID_RE.match(sid) and os.path.isfile(meta_path):
            try:
                meta = _read_json(meta_path)
            except (OSError, ValueError):
                continue
            if with_text:
                meta["text"] = text_of(base, sid)
            out.append(meta)
    return out


def get(base, sid, with_text=False):
    if not isinstance(sid, str) or not ID_RE.match(sid):
        raise LibraryError("INVALID_REQUEST", "A strategy id is 2 to 31 lowercase letters, digits or dashes, for example trend-eurusd.")
    path = os.path.join(_strategies(base), sid, "strategy.json")
    if not os.path.isfile(path):
        raise LibraryError("STRATEGY_NOT_FOUND", f"There is no strategy {sid}. list_strategies (or mt5 strategy list) shows them.")
    meta = _read_json(path)
    if with_text:
        meta["text"] = text_of(base, sid)
    return meta


def text_of(base, sid):
    try:
        with open(os.path.join(_strategies(base), sid, "strategy.md"), encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


def _save_meta(base, meta):
    meta["updated"] = _now()
    _write(os.path.join(_strategies(base), meta["id"], "strategy.json"), json.dumps(meta, indent=2, ensure_ascii=False) + "\n")


def _limits(raw):
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise LibraryError("INVALID_REQUEST", f"limits is an object with any of: {', '.join(LIMIT_KEYS)}.")
    out = {}
    for key, value in raw.items():
        if key not in LIMIT_KEYS:
            raise LibraryError("INVALID_REQUEST", f"Unknown limit {key}: use {', '.join(LIMIT_KEYS)}.")
        kind, low, high = LIMIT_KEYS[key]
        if value is None:
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float)) or (kind is int and int(value) != value) or not low <= value <= high:
            raise LibraryError("INVALID_REQUEST", f"{key} must be a {'whole ' if kind is int else ''}number from {low} to {high}.")
        out[key] = kind(value)
    return out


def save(base, sid, text=None, name=None, executor=None, symbols=None, timeframe=None, limits=None):
    """Create a strategy (status draft) or change one. Changed rules make a new version; the old
    one is kept. Returns (meta, what changed)."""
    if not isinstance(sid, str) or not ID_RE.match(sid):
        raise LibraryError("INVALID_REQUEST", "A strategy id is 2 to 31 lowercase letters, digits or dashes, for example trend-eurusd.")
    folder = os.path.join(_strategies(base), sid)
    existing = os.path.isfile(os.path.join(folder, "strategy.json"))
    if existing:
        meta = get(base, sid)
    else:
        if not text:
            raise LibraryError("INVALID_REQUEST", "A new strategy needs its rules (text).")
        taken = [m.get("magic", MAGIC_BASE) for m in load_all(base)]
        meta = {"id": sid, "name": sid, "executor": "claude", "status": "draft", "symbols": [], "timeframe": "H1",
                "limits": {}, "version": 0, "magic": max(taken + [MAGIC_BASE]) + 1, "created": _now()}
    changed = []
    if name is not None:
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 60:
            raise LibraryError("INVALID_REQUEST", "name is 1 to 60 characters.")
        meta["name"] = name.strip()
    if executor is not None:
        if executor not in EXECUTORS:
            raise LibraryError("INVALID_REQUEST", "executor is claude or robot.")
        if executor != meta["executor"]:
            if meta["status"] in ("active", "finishing"):
                raise LibraryError("STRATEGY_ACTIVE", "Pause the strategy before changing who executes it.")
            meta["executor"] = executor
            changed.append("executor")
    if symbols is not None:
        if not isinstance(symbols, list) or not 1 <= len(symbols) <= 20 or not all(isinstance(s, str) and re.match(r"^[A-Za-z0-9._#&+\-]{1,64}$", s) for s in symbols):
            raise LibraryError("INVALID_REQUEST", "symbols is a list of 1 to 20 broker symbols, for example [\"EURUSDm\"].")
        if sorted(symbols) != sorted(meta["symbols"]):
            if meta["status"] == "active":
                _check_symbols_free(base, sid, symbols)
            meta["symbols"] = list(dict.fromkeys(symbols))
            changed.append("symbols")
    if timeframe is not None:
        if timeframe not in TIMEFRAME_MINUTES:
            raise LibraryError("INVALID_REQUEST", f"timeframe is one of {', '.join(TIMEFRAME_MINUTES)}.")
        if timeframe != meta["timeframe"]:
            meta["timeframe"] = timeframe
            changed.append("timeframe")
    if limits is not None:
        new_limits = _limits(limits)
        if new_limits != meta.get("limits", {}):
            meta["limits"] = new_limits
            changed.append("limits")
    os.makedirs(os.path.join(folder, "versions"), exist_ok=True)
    if text is not None:
        if not isinstance(text, str) or not text.strip() or len(text) > 20000:
            raise LibraryError("INVALID_REQUEST", "The rules (text) are 1 to 20000 characters.")
        if text.strip() != text_of(base, sid).strip():
            meta["version"] += 1
            _write(os.path.join(folder, "versions", f"v{meta['version']}.md"), text.strip() + "\n")
            _write(os.path.join(folder, "strategy.md"), text.strip() + "\n")
            changed.append("rules")
            if meta["status"] == "tested":
                meta["status"] = "draft"  # a robot's backtest was for the old rules
    _save_meta(base, meta)
    return meta, changed


def _check_symbols_free(base, sid, symbols):
    for other in load_all(base):
        if other["id"] != sid and other["status"] == "active":
            shared = sorted(set(other["symbols"]) & set(symbols))
            if shared:
                raise LibraryError("SYMBOL_TAKEN", f"{', '.join(shared)} already belongs to the active strategy {other['id']}: one active strategy per symbol. Pause it first (it finishes its open trades), then activate this one.")


def set_status(base, sid, status):
    """active, paused or retired. Pausing or retiring an active strategy makes it finish first.
    Returns (meta, a sentence saying what happens)."""
    meta = get(base, sid)
    if status not in ("active", "paused", "retired"):
        raise LibraryError("INVALID_REQUEST", "status is active, paused or retired.")
    current = meta["status"]
    if status == "active":
        if meta["executor"] == "robot" and not robot_tested(meta):
            raise LibraryError("ROBOT_NOT_TESTED", f"Strategy {sid}'s robot must be compiled for its current rules and backtested before it trades: /mt5:robot {sid}.")
        if not meta["symbols"]:
            raise LibraryError("INVALID_REQUEST", "Set the strategy's symbols before activating it.")
        if not text_of(base, sid).strip():
            raise LibraryError("INVALID_REQUEST", "The strategy has no rules yet.")
        _check_symbols_free(base, sid, meta["symbols"])
        meta["status"] = "active"
        meta.pop("then", None)
        meta["activated"] = _now()
        if meta["executor"] == "robot":
            meta["live"] = {"robot_version": meta["robot"]["version"], "since": _now()}
            note = f"{sid} is active: its robot (version {meta['robot']['version']}, the one backtested) trades {', '.join(meta['symbols'])} inside MT5 once MT5 restarts with it, while unattended trading is on."
        else:
            note = f"{sid} is active: it trades {', '.join(meta['symbols'])} on {meta['timeframe']} at each check while unattended trading is on."
    elif current in ("active", "finishing"):
        meta["status"] = "finishing"
        meta["then"] = status
        note = f"{sid} opens nothing new from now on. It keeps managing its open positions by its rules until they are closed, then becomes {status}."
    else:
        meta["status"] = status
        meta.pop("then", None)
        note = f"{sid} is {status}."
    _save_meta(base, meta)
    return meta, note


def settle(base, open_by_magic):
    """Finishing strategies whose positions and orders are all closed take their next status.
    open_by_magic: {magic: number of open positions and pending orders}. Returns the ids settled."""
    done = []
    for meta in load_all(base):
        if meta["status"] == "finishing" and not open_by_magic.get(meta["magic"]):
            meta["status"] = meta.pop("then", "paused")
            _save_meta(base, meta)
            done.append(meta["id"])
    return done


def finish(base, sid):
    """A finishing strategy whose trades are all closed (a robot said so) takes its next status.
    Returns the new status, or None when it was not finishing."""
    meta = get(base, sid)
    if meta["status"] != "finishing":
        return None
    meta["status"] = meta.pop("then", "paused")
    _save_meta(base, meta)
    return meta["status"]


def by_magic(base):
    return {m["magic"]: m for m in load_all(base)}


def symbol_busy(base, sid, symbol, open_by_symbol_magic):
    """Another strategy still finishing its trades on this symbol: the new one waits for it."""
    for other in load_all(base):
        if other["id"] != sid and other["status"] == "finishing" and open_by_symbol_magic.get((symbol, other["magic"])):
            return other["id"]
    return None


# ---------------------------------------------------------------- when checks run

def next_check(base, now, offset=0, after_close=60):
    """(when, [ids]): the next time a Claude strategy's candle closes (plus after_close), and the
    strategies due then. (None, []) when no Claude strategy is active or finishing."""
    best, ids = None, []
    for meta in load_all(base):
        if meta["executor"] != "claude" or meta["status"] not in ("active", "finishing"):
            continue
        period = TIMEFRAME_MINUTES.get(meta["timeframe"], 60) * 60
        at = ((now - after_close + offset) // period + 1) * period - offset + after_close
        if best is None or at < best:
            best, ids = at, [meta["id"]]
        elif at == best:
            ids.append(meta["id"])
    return best, ids


# ---------------------------------------------------------------- robots

def save_robot_code(base, sid, code):
    """Keep a new version of a robot strategy's code. Returns (meta, robot version, path)."""
    meta = get(base, sid)
    if meta["executor"] != "robot":
        raise LibraryError("NOT_A_ROBOT", f"Strategy {sid} is executed by Claude. A robot needs a strategy with executor robot: save_strategy with executor robot (a new id keeps the Claude one as it is).")
    if not text_of(base, sid).strip():
        raise LibraryError("INVALID_REQUEST", "Write the strategy's rules first: the robot follows them.")
    folder = os.path.join(_strategies(base), sid, "robot")
    os.makedirs(folder, exist_ok=True)
    robot = meta.get("robot") or {"version": 0}
    robot = {"version": robot["version"] + 1, "rules_version": meta["version"], "compiled": None, "saved": _now()}
    path = os.path.join(folder, f"v{robot['version']}.mq5")
    _write(path, code)
    meta["robot"] = robot
    if meta["status"] == "tested":
        meta["status"] = "draft"  # the backtest was for the old code
    _save_meta(base, meta)
    return meta, robot["version"], path


def robot_code(base, sid, version=None):
    meta = get(base, sid)
    robot = meta.get("robot")
    if not robot:
        return None
    try:
        with open(os.path.join(_strategies(base), sid, "robot", f"v{version or robot['version']}.mq5"), encoding="utf-8") as f:
            return f.read()
    except OSError:
        return None


def mark_compiled(base, sid, version, ok, warnings=0, limits=None):
    """limits: the header of limits it was compiled with, to notice settings changed since."""
    meta = get(base, sid)
    if meta.get("robot", {}).get("version") == version:
        meta["robot"].update(compiled=_now() if ok else None, ok=ok, warnings=warnings, limits=limits)
        _save_meta(base, meta)
    return meta


def robot_ready(meta):
    """The robot's latest code compiled, and for the current rules."""
    robot = meta.get("robot") or {}
    return bool(robot.get("compiled")) and robot.get("rules_version") == meta["version"]


def robot_tested(meta):
    """Its current robot compiled for the current rules, and backtested."""
    return robot_ready(meta) and meta["robot"].get("tested") is True


def record_backtest(base, sid, result):
    """Keep a backtest's results. A strategy whose current robot passed one becomes tested."""
    meta = get(base, sid)
    folder = os.path.join(_strategies(base), sid, "backtests")
    os.makedirs(folder, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    result = dict(result, rules_version=meta["version"], robot_version=(meta.get("robot") or {}).get("version"), run=_now())
    _write(os.path.join(folder, f"{stamp}-r{result['robot_version']}.json"), json.dumps(result, indent=2, ensure_ascii=False) + "\n")
    meta["last_backtest"] = {k: result.get(k) for k in ("run", "robot_version", "rules_version", "symbol", "timeframe", "from", "to", "summary")}
    if robot_ready(meta):
        meta["robot"]["tested"] = True
    if robot_ready(meta) and meta["status"] == "draft":
        meta["status"] = "tested"
    _save_meta(base, meta)
    return meta


def backtests(base, sid):
    folder = os.path.join(_strategies(base), sid, "backtests")
    out = []
    if os.path.isdir(folder):
        for name in sorted(os.listdir(folder)):
            if name.endswith(".json"):
                try:
                    data = _read_json(os.path.join(folder, name))
                except (OSError, ValueError):
                    continue
                out.append({k: data.get(k) for k in ("run", "robot_version", "rules_version", "symbol", "timeframe", "from", "to", "model", "deposit", "summary")})
    return out


def timings(base):
    """How long earlier backtests took, for all strategies: to estimate the next one."""
    out = []
    for path in glob.glob(os.path.join(glob.escape(_strategies(base)), "*", "backtests", "*.json")):
        try:
            data = _read_json(path)
            days = (datetime.date.fromisoformat(data["to"]) - datetime.date.fromisoformat(data["from"])).days
            if days > 0 and data["test_seconds"] is not None:
                out.append({"strategy": os.path.basename(os.path.dirname(os.path.dirname(path))), "days": days,
                            **{k: data[k] for k in ("run", "symbol", "model", "seconds", "test_seconds")}})
        except (OSError, ValueError, KeyError, TypeError):
            continue  # from before 0.5.7, or damaged
    return out


def working_robots(base):
    """Robot strategies that run inside MT5 now: active or finishing, with the version put live."""
    return [m for m in load_all(base) if m["executor"] == "robot" and m["status"] in ("active", "finishing") and m.get("live")]
