#!/usr/bin/env python3
"""MT5 MCP server for Claude Code, v0.3.

Speaks the Model Context Protocol (JSON-RPC 2.0, one message per line) on
stdin/stdout, and reads and trades a MetaTrader 5 terminal through MetaQuotes'
official `MetaTrader5` Python package. That package exists only for Windows
Python, so on Linux this file runs under Windows Python inside Wine (see
scripts/run-server). It depends on nothing but the standard library and
MetaTrader5, so there is little to install under Wine and little to review.

Trading is off unless the plugin's allow_trading setting is on, and every
limit (live accounts, lot size, symbols, orders a day, stop loss, open
positions, daily loss, the stop file) is checked
here, in code, before anything is sent: see "Trading" below. Whatever a
prompt says, the server refuses what the settings do not allow.

The broker login is not handled here: the MT5 terminal is logged in by you,
and this server attaches to it.
"""
import datetime
import json
import os
import re
import sys
import traceback
from decimal import Decimal, InvalidOperation

import library  # the strategy library, next to this file
import robots   # compiling and backtesting robot strategies

SERVER_NAME = "mt5"
SERVER_VERSION = "0.5.9"
PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")

ENVIRONMENTS = {0: "demo", 1: "contest", 2: "live"}
POSITION_SIDES = {0: "buy", 1: "sell"}
ORDER_TYPES = {
    0: "buy", 1: "sell", 2: "buy_limit", 3: "sell_limit", 4: "buy_stop",
    5: "sell_stop", 6: "buy_stop_limit", 7: "sell_stop_limit", 8: "close_by",
}
DEAL_TYPES = {0: "buy", 1: "sell", 2: "balance", 3: "credit", 4: "charge", 5: "correction", 6: "bonus", 7: "commission"}
DEAL_ENTRIES = {0: "in", 1: "out", 2: "in_out", 3: "out_by"}
SYMBOL_TRADE_MODES = {0: "disabled", 1: "long_only", 2: "short_only", 3: "close_only", 4: "full"}
TIMEFRAMES = ("M1", "M5", "M15", "M30", "H1", "H4", "D1", "W1", "MN1")
SYMBOL_RE = re.compile(r"^[A-Za-z0-9._#&+\-]{1,64}$")
QUERY_RE = re.compile(r"^[A-Za-z0-9._#&+\-]{0,32}$")


class ToolError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


# ---------------------------------------------------------------- MT5 access

_lib = None

# Every "not ready" message ends with the user's next step. The steps use the plugin's short
# "mt5" command, which /mt5:setup installs.
MT5_COMMAND_NOTE = " (If the user's terminal says \"mt5: command not found\", they run /mt5:setup in Claude Code first, then open a new terminal.)"


def setup_step(problem, step, windows):
    """The message for something not ready: windows is the step on Windows, which has no mt5 command."""
    if library.WINDOWS:
        return f"{problem} Next step for the user: {windows}"
    return f"{problem} Next step for the user: {step}{MT5_COMMAND_NOTE}"


def windows_install():
    script = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "setup", "install-windows.ps1")
    return (f'in PowerShell, `powershell -ExecutionPolicy Bypass -File "{script}"` (installs MT5 if needed and the plugin\'s own Python, '
            "a few minutes), then log in to their account in MT5, then restart Claude Code.")


WINDOWS_LOGIN = "in MT5, File > Login to Trade Account: the account number, the password and the server, with \"Save password\" ticked. The password is typed there only, never in this chat."


def mt5():
    """The MetaTrader5 module, attached to a running, logged-in terminal."""
    global _lib
    problem = os.environ.get("MT5_SETUP_PROBLEM")
    if problem:
        raise ToolError("SETUP_NEEDED", setup_step(
            f"The mt5 plugin is installed, but MT5 is not set up on this computer yet: {problem}",
            "in a terminal, `mt5 install` (installs Wine, MT5 and Python, 5 to 10 minutes; it asks their Linux password once), "
            "then `mt5 login`, then restart Claude Code. /mt5:setup checks everything and says the same.",
            windows_install()))
    if _lib is None:
        try:
            import MetaTrader5 as lib
        except ImportError:
            raise ToolError("MT5_LIBRARY_MISSING", setup_step(
                "The MetaTrader5 Python package is not installed yet.",
                "in a terminal, `mt5 install` (it skips what is already there), then restart Claude Code.",
                windows_install()))
        _lib = lib
    if _lib.terminal_info() is None:
        path = os.environ.get("MT5_TERMINAL_PATH")
        ok = _lib.initialize(path=path) if path else _lib.initialize()
        if not ok:
            code, message = _last_error()
            raise ToolError("MT5_NOT_CONNECTED", setup_step(
                f"MT5 is not running, or it does not answer ({code}: {message}).",
                "if MT5 is closed, `mt5 start` in a terminal, wait a minute and ask again. If MT5 is open, a window "
                "inside it is probably waiting for an answer (\"Open an account\", a login box, an update): close it, "
                "or run `mt5 login`, which restarts MT5 logged in. On a VPS, `mt5 screen` shows MT5's window.",
                "open MetaTrader 5 from the Start menu and log in, wait a minute and ask again. If it is open, a window inside it is "
                "probably waiting for an answer: close it. MT5 and Claude Code must run as the same Windows user, and neither (or both) as administrator."))
    return _lib


def _last_error():
    try:
        code, message = _lib.last_error()
        return code, message
    except Exception:
        return "?", "unknown error"


def account_or_fail(lib):
    info = lib.account_info()
    if info is None:
        raise ToolError("NOT_LOGGED_IN", setup_step(
            "MT5 is running but not logged in to a trade account.",
            "in a terminal, `mt5 login`: the account number, the server exactly as the broker shows it "
            "(for example Exness-MT5Trial9) and the password. The password is typed there only, never in this chat.",
            WINDOWS_LOGIN))
    return info


def broker_time(seconds):
    """MT5 gives times in the broker's server time, as seconds since 1970."""
    if not seconds:
        return None
    return datetime.datetime.fromtimestamp(int(seconds), datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def rows(data):
    """A list of plain dicts from what MT5 returns: a tuple of named tuples, or a numpy structured array."""
    if data is None:
        return []
    names = getattr(getattr(data, "dtype", None), "names", None)
    if names:
        return [{n: _plain(row[n]) for n in names} for row in data]
    out = []
    for row in data:
        out.append({k: _plain(v) for k, v in (row._asdict() if hasattr(row, "_asdict") else dict(row)).items()})
    return out


def _plain(value):
    if hasattr(value, "item") and not isinstance(value, (str, bytes)):
        return value.item()
    return value


# ---------------------------------------------------------------- arguments

def arg_symbol(args, required=True):
    symbol = args.get("symbol")
    if symbol in (None, ""):
        if required:
            raise ToolError("INVALID_REQUEST", "symbol is required.")
        return None
    if not isinstance(symbol, str) or not SYMBOL_RE.match(symbol):
        raise ToolError("INVALID_REQUEST", "symbol must be a broker symbol such as EURUSD.")
    return symbol


def arg_int(args, name, default, low, high):
    value = args.get(name, default)
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise ToolError("INVALID_REQUEST", f"{name} must be a whole number from {low} to {high}.")
    return value


def ensure_symbol(lib, symbol):
    info = lib.symbol_info(symbol)
    if info is None or not info.visible:
        lib.symbol_select(symbol, True)
        info = lib.symbol_info(symbol)
    if info is None:
        raise ToolError("SYMBOL_NOT_FOUND", f"This broker has no symbol {symbol}. Use list_symbols to find its name.")
    return info


# ---------------------------------------------------------------- tools

def terminal_status(args):
    lib = mt5()
    term = lib.terminal_info()
    acc = lib.account_info()
    return {
        "trading_settings": Settings().public(),
        "server_version": SERVER_VERSION,
        "library_version": getattr(lib, "__version__", None),
        "terminal": {
            "name": term.name,
            "company": term.company,
            "build": term.build,
            "connected_to_broker": bool(term.connected),
            "algo_trading_allowed": bool(term.trade_allowed),
            "ping_ms": round(term.ping_last / 1000, 1) if term.ping_last else None,
        },
        "account": None if acc is None else {
            "login": acc.login,
            "server": acc.server,
            "environment": ENVIRONMENTS.get(acc.trade_mode, "unknown"),
        },
    }


def get_account(args):
    lib = mt5()
    acc = account_or_fail(lib)
    return {
        "login": acc.login,
        "name": acc.name,
        "server": acc.server,
        "company": acc.company,
        "environment": ENVIRONMENTS.get(acc.trade_mode, "unknown"),
        "currency": acc.currency,
        "leverage": acc.leverage,
        "balance": acc.balance,
        "equity": acc.equity,
        "profit": acc.profit,
        "margin": acc.margin,
        "free_margin": acc.margin_free,
        "margin_level_percent": round(acc.margin_level, 2) if acc.margin else None,
        "hedging": acc.margin_mode == 2,
        "account_allows_trading": bool(acc.trade_allowed),
    }


def owner_names():
    """magic number -> who placed it: a strategy id, "manual" (by hand through a chat) or None."""
    names = {MAGIC_OPEN: "manual"}
    try:
        names.update({magic: meta["id"] for magic, meta in library.by_magic(library.base_dir()).items()})
    except (OSError, ValueError):
        pass
    return names


def owner(names, magic):
    return names.get(magic, "manual" if magic == MAGIC_MANAGE else "outside the plugin")


def list_positions(args):
    lib = mt5()
    account_or_fail(lib)
    names = owner_names()
    symbol = arg_symbol(args, required=False)
    data = lib.positions_get(symbol=symbol) if symbol else lib.positions_get()
    positions = [
        {
            "ticket": p["ticket"],
            "symbol": p["symbol"],
            "side": POSITION_SIDES.get(p["type"], p["type"]),
            "volume": p["volume"],
            "open_price": p["price_open"],
            "current_price": p["price_current"],
            "stop_loss": p["sl"] or None,
            "take_profit": p["tp"] or None,
            "profit": p["profit"],
            "swap": p["swap"],
            "opened": broker_time(p["time"]),
            "strategy": owner(names, p["magic"]),
            "magic": p["magic"],
            "comment": p["comment"],
        }
        for p in rows(data)
    ]
    return {"count": len(positions), "total_profit": round(sum(p["profit"] + p["swap"] for p in positions), 2), "positions": positions}


def list_orders(args):
    lib = mt5()
    account_or_fail(lib)
    symbol = arg_symbol(args, required=False)
    data = lib.orders_get(symbol=symbol) if symbol else lib.orders_get()
    names = owner_names()
    orders = [
        {
            "ticket": o["ticket"],
            "symbol": o["symbol"],
            "type": ORDER_TYPES.get(o["type"], o["type"]),
            "volume": o["volume_current"],
            "price": o["price_open"],
            "stop_loss": o["sl"] or None,
            "take_profit": o["tp"] or None,
            "placed": broker_time(o["time_setup"]),
            "expires": broker_time(o["time_expiration"]),
            "strategy": owner(names, o["magic"]),
            "comment": o["comment"],
        }
        for o in rows(data)
    ]
    return {"count": len(orders), "orders": orders}


def get_quote(args):
    lib = mt5()
    symbol = arg_symbol(args)
    info = ensure_symbol(lib, symbol)
    tick = lib.symbol_info_tick(symbol)
    return {
        "symbol": symbol,
        "description": info.description,
        "bid": tick.bid if tick else None,
        "ask": tick.ask if tick else None,
        "spread_points": info.spread,
        "digits": info.digits,
        "point": info.point,
        "quote_time": broker_time(tick.time) if tick else None,
        "trade_mode": SYMBOL_TRADE_MODES.get(info.trade_mode, info.trade_mode),
        "volume_min": info.volume_min,
        "volume_max": info.volume_max,
        "volume_step": info.volume_step,
        "contract_size": info.trade_contract_size,
        "profit_currency": info.currency_profit,
    }


def get_candles(args):
    lib = mt5()
    symbol = arg_symbol(args)
    timeframe = args.get("timeframe", "H1")
    if timeframe not in TIMEFRAMES:
        raise ToolError("INVALID_REQUEST", f"timeframe must be one of {', '.join(TIMEFRAMES)}.")
    count = arg_int(args, "count", 100, 1, 1000)
    ensure_symbol(lib, symbol)
    data = lib.copy_rates_from_pos(symbol, getattr(lib, "TIMEFRAME_" + timeframe), 0, count)
    if data is None:
        code, message = _last_error()
        raise ToolError("NO_DATA", f"MT5 returned no candles for {symbol} {timeframe} ({code}: {message}).")
    candles = [
        {"time": broker_time(r["time"]), "open": r["open"], "high": r["high"], "low": r["low"], "close": r["close"], "tick_volume": r["tick_volume"], "spread": r["spread"]}
        for r in rows(data)
    ]
    return {"symbol": symbol, "timeframe": timeframe, "count": len(candles), "candles": candles}


# ---------------------------------------------------------------- indicators
#
# Exact values, computed here from MT5's candles, so Claude reads numbers instead of working them
# out from raw prices. Conventions are those of MT5's built-in indicators, so values match its
# charts: RSI with Wilder's smoothing, ATR as a simple average of the true range, MACD's signal as
# a simple average of the MACD line, Bollinger bands from the population standard deviation, EMA
# seeded with a simple average. Only CLOSED candles are used: the candle still forming is left out.

INDICATORS = ("sma", "ema", "rsi", "atr", "macd", "bollinger", "highest", "lowest")
WARMUP = 5  # periods of extra history, so EMA, RSI and MACD have settled to MT5's values


def _sma(values, n):
    out, total = [None] * len(values), 0.0
    for i, v in enumerate(values):
        total += v
        if i >= n:
            total -= values[i - n]
        if i >= n - 1:
            out[i] = total / n
    return out


def _ema(values, n):
    out, k = [None] * len(values), 2.0 / (n + 1)
    if len(values) < n:
        return out
    out[n - 1] = sum(values[:n]) / n
    for i in range(n, len(values)):
        out[i] = values[i] * k + out[i - 1] * (1 - k)
    return out


def _rsi(closes, n):
    out = [None] * len(closes)
    if len(closes) <= n:
        return out
    gains = [max(closes[i] - closes[i - 1], 0.0) for i in range(1, len(closes))]
    losses = [max(closes[i - 1] - closes[i], 0.0) for i in range(1, len(closes))]
    avg_gain, avg_loss = sum(gains[:n]) / n, sum(losses[:n]) / n
    for i in range(n, len(closes)):
        if i > n:
            avg_gain = (avg_gain * (n - 1) + gains[i - 1]) / n
            avg_loss = (avg_loss * (n - 1) + losses[i - 1]) / n
        out[i] = 100.0 if avg_loss == 0 else 100.0 - 100.0 / (1 + avg_gain / avg_loss)
    return out


def _atr(highs, lows, closes, n):
    true_range = [highs[0] - lows[0]] + [
        max(highs[i], closes[i - 1]) - min(lows[i], closes[i - 1]) for i in range(1, len(closes))
    ]
    return _sma(true_range, n)


def _window(values, n, pick):
    return [pick(values[i - n + 1:i + 1]) if i >= n - 1 else None for i in range(len(values))]


def _indicator(spec, candles):
    """One indicator over the candles: (its key, its values or a dict of value lists)."""
    if not isinstance(spec, dict) or spec.get("name") not in INDICATORS:
        raise ToolError("INVALID_REQUEST", f"each indicator needs a name: one of {', '.join(INDICATORS)}.")
    name = spec["name"]
    closes = [c["close"] for c in candles]
    if name == "macd":
        fast, slow, signal = (arg_int(spec, k, d, 1, 500) for k, d in (("fast", 12), ("slow", 26), ("signal", 9)))
        if fast >= slow:
            raise ToolError("INVALID_REQUEST", "macd: fast must be smaller than slow.")
        fast_ema, slow_ema = _ema(closes, fast), _ema(closes, slow)
        main = [f - s if f is not None and s is not None else None for f, s in zip(fast_ema, slow_ema)]
        start = next((i for i, v in enumerate(main) if v is not None), len(main))
        sig = [None] * start + _sma(main[start:], signal)
        hist = [m - g if m is not None and g is not None else None for m, g in zip(main, sig)]
        return f"macd_{fast}_{slow}_{signal}", {"main": main, "signal": sig, "histogram": hist}
    period = arg_int(spec, "period", {"rsi": 14, "atr": 14, "bollinger": 20}.get(name, 20), 1, 500)
    if name == "sma":
        return f"sma_{period}", _sma(closes, period)
    if name == "ema":
        return f"ema_{period}", _ema(closes, period)
    if name == "rsi":
        return f"rsi_{period}", _rsi(closes, period)
    if name == "atr":
        return f"atr_{period}", _atr([c["high"] for c in candles], [c["low"] for c in candles], closes, period)
    if name == "highest":
        return f"highest_{period}", _window([c["high"] for c in candles], period, max)
    if name == "lowest":
        return f"lowest_{period}", _window([c["low"] for c in candles], period, min)
    deviations = spec.get("deviations", 2)
    if isinstance(deviations, bool) or not isinstance(deviations, (int, float)) or not 0 < deviations <= 10:
        raise ToolError("INVALID_REQUEST", "bollinger: deviations must be a number from 0 to 10.")
    middle = _sma(closes, period)
    spread = [
        (sum((x - middle[i]) ** 2 for x in closes[i - period + 1:i + 1]) / period) ** 0.5 if middle[i] is not None else None
        for i in range(len(closes))
    ]
    upper = [m + deviations * d if m is not None else None for m, d in zip(middle, spread)]
    lower = [m - deviations * d if m is not None else None for m, d in zip(middle, spread)]
    return f"bollinger_{period}_{deviations:g}", {"upper": upper, "middle": middle, "lower": lower}


def _longest(spec):
    """How many candles an indicator needs before its first value."""
    if not isinstance(spec, dict):
        return 20

    def whole(key, default):
        value = spec.get(key, default)
        return value if isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= 500 else default

    return whole("slow", 26) + whole("signal", 9) if spec.get("name") == "macd" else whole("period", 20)


def get_indicators(args):
    lib = mt5()
    symbol = arg_symbol(args)
    timeframe = args.get("timeframe", "H1")
    if timeframe not in TIMEFRAMES:
        raise ToolError("INVALID_REQUEST", f"timeframe must be one of {', '.join(TIMEFRAMES)}.")
    specs = args.get("indicators")
    if not isinstance(specs, list) or not 1 <= len(specs) <= 10:
        raise ToolError("INVALID_REQUEST", "indicators must be a list of 1 to 10, for example [{\"name\": \"ema\", \"period\": 50}, {\"name\": \"rsi\"}].")
    last = arg_int(args, "last", 3, 1, 100)
    longest = max(_longest(spec) for spec in specs)
    count = min(last + longest * WARMUP + 50, 5000)
    info = ensure_symbol(lib, symbol)
    # Position 1, not 0: the candle at position 0 is still forming.
    data = lib.copy_rates_from_pos(symbol, getattr(lib, "TIMEFRAME_" + timeframe), 1, count)
    if data is None:
        code, message = _last_error()
        raise ToolError("NO_DATA", f"MT5 returned no candles for {symbol} {timeframe} ({code}: {message}).")
    candles = rows(data)
    digits = info.digits

    def tail(values, places):
        return [None if v is None else round(v, places) for v in values[-last:]]

    out = {}
    for spec in specs:
        key, values = _indicator(spec, candles)
        # Two decimals more than the price, so "close above the average" is never decided by rounding.
        places = 2 if key.startswith("rsi") else digits + 2
        out[key] = {k: tail(v, places) for k, v in values.items()} if isinstance(values, dict) else tail(values, places)
    if len(candles) < count:
        note = f"Only {len(candles)} closed candles are available: values near the start of the history may differ slightly from MT5's chart."
    else:
        note = "Values match MT5's built-in indicators."
    return {
        "symbol": symbol,
        "timeframe": timeframe,
        "closed_candles": [
            {"time": broker_time(c["time"]), "open": c["open"], "high": c["high"], "low": c["low"], "close": c["close"]}
            for c in candles[-last:]
        ],
        "indicators": out,
        "note": "Closed candles only, oldest first: the last is the most recent CLOSED candle (the one still forming is left out). Each indicator list lines up with closed_candles. " + note,
    }


def get_history(args):
    lib = mt5()
    account_or_fail(lib)
    days = arg_int(args, "days", 7, 1, 365)
    symbol = arg_symbol(args, required=False)
    # Broker times are "server time as if UTC"; a day of margin on each side keeps the range inclusive.
    end = datetime.datetime.now() + datetime.timedelta(days=1)
    start = end - datetime.timedelta(days=days + 1)
    data = rows(lib.history_deals_get(start, end))
    names = owner_names()
    # A trade belongs to whoever opened it: the magic of its opening deal (closing deals may carry
    # another, for example the one of a close through a chat).
    opened_by = {d["position_id"]: d["magic"] for d in data if d["entry"] == 0 and d["position_id"]}
    deals = []
    for d in data:
        if symbol and d["symbol"] != symbol:
            continue
        deals.append({
            "ticket": d["ticket"],
            "order": d["order"],
            "position": d["position_id"],
            "time": broker_time(d["time"]),
            "type": DEAL_TYPES.get(d["type"], d["type"]),
            "entry": DEAL_ENTRIES.get(d["entry"], d["entry"]),
            "symbol": d["symbol"],
            "volume": d["volume"],
            "price": d["price"],
            "profit": d["profit"],
            "commission": d["commission"],
            "swap": d["swap"],
            "fee": d.get("fee", 0.0),
            "strategy": owner(names, opened_by.get(d["position_id"], d["magic"])) if d["type"] in (0, 1) else None,
            "comment": d["comment"],
        })
    trading = [d for d in deals if d["type"] in ("buy", "sell")]
    net = sum(d["profit"] + d["commission"] + d["swap"] + d["fee"] for d in trading)
    by_strategy = {}
    for d in trading:
        row = by_strategy.setdefault(d["strategy"], {"net": 0.0, "closed_trades": 0, "won": 0, "lost": 0})
        result = d["profit"] + d["commission"] + d["swap"] + d["fee"]
        row["net"] += result
        if d["entry"] in ("out", "out_by"):
            row["closed_trades"] += 1
            row["won" if result > 0 else "lost"] += 1
    for row in by_strategy.values():
        row["net"] = round(row["net"], 2)
    return {"days": days, "count": len(deals), "net_trading_result": round(net, 2), "by_strategy": by_strategy, "deals": deals}


def list_symbols(args):
    lib = mt5()
    query = args.get("query", "")
    if not isinstance(query, str) or not QUERY_RE.match(query):
        raise ToolError("INVALID_REQUEST", "query must be letters, digits or . _ # & + - (up to 32).")
    limit = arg_int(args, "limit", 50, 1, 500)
    data = lib.symbols_get(group=f"*{query}*") if query else lib.symbols_get()
    symbols = [{"name": s["name"], "description": s["description"], "path": s["path"]} for s in rows(data)]
    return {"count": len(symbols), "symbols": symbols[:limit], "truncated": len(symbols) > limit}


# ---------------------------------------------------------------- trading
#
# Every trading tool goes through trading_gate() (settings, account, terminal)
# and then through order_check() before order_send(). Orders this server opens
# carry MAGIC_OPEN, so the daily limit counts only them; closes, stop changes
# and cancels carry MAGIC_MANAGE and do not count, since they reduce risk.

MAGIC_OPEN = 26120401
MAGIC_MANAGE = 26120402
DEVIATION_POINTS = 20
REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9-]{6,24}$")

# MetaTrader 5 constants (the library defines the same values).
ACTION_DEAL, ACTION_PENDING, ACTION_SLTP, ACTION_REMOVE = 1, 5, 6, 8
TIME_GTC, TIME_SPECIFIED = 0, 2
FILLING_FOK, FILLING_IOC, FILLING_RETURN = 0, 1, 2
PENDING_TYPES = {("buy", "limit"): 2, ("sell", "limit"): 3, ("buy", "stop"): 4, ("sell", "stop"): 5}
RETCODE_OK = {10008: "placed", 10009: "done", 10010: "done_partial"}
RETCODE_ERRORS = {
    10004: ("REQUOTE", "The price moved. Get a fresh quote and ask the user again."),
    10006: ("ORDER_REJECTED", "The broker rejected the order. Nothing was opened."),
    10013: ("INVALID_REQUEST", "The broker found the request invalid."),
    10014: ("INVALID_VOLUME", "The broker refused this volume."),
    10015: ("INVALID_PRICE", "The broker refused this price."),
    10016: ("INVALID_STOPS", "Stop loss or take profit is too close to the price, or on the wrong side."),
    10017: ("TRADING_DISABLED", "Trading is disabled for this account or symbol."),
    10018: ("MARKET_CLOSED", "The market is closed. Nothing was sent."),
    10019: ("NO_MONEY", "Not enough free margin for this order."),
    10020: ("PRICE_CHANGED", "The price changed. Get a fresh quote and ask the user again."),
    10021: ("NO_PRICE", "The broker has no price for this symbol now."),
    10024: ("TOO_MANY_REQUESTS", "Too many requests. Wait before trying again."),
    10026: ("AUTOTRADING_DISABLED", "The broker's server has disabled automated trading for this account."),
    10027: ("AUTOTRADING_DISABLED", "Algo Trading is off in MT5: the user clicks the Algo Trading button in MT5's toolbar (green = on), or runs `mt5 login`, which turns it on."),
    10030: ("INVALID_FILL", "The broker does not support this order filling type for the symbol."),
    10031: ("NO_CONNECTION", "MT5 has no connection to the broker."),
    10040: ("POSITION_LIMIT", "The broker's limit on open positions is reached."),
}


class Settings:
    """The plugin's options, given by Claude Code as environment variables (see .mcp.json).
    A missing or unreadable value falls back to the cautious default."""

    def __init__(self, env=os.environ):
        self.allow_trading = _flag(env.get("MT5_ALLOW_TRADING"), False)
        self.allow_live = _flag(env.get("MT5_ALLOW_LIVE"), False)
        self.require_stop_loss = _flag(env.get("MT5_REQUIRE_STOP_LOSS"), True)
        self.max_volume = _number(env.get("MT5_MAX_VOLUME"), Decimal("0.10"))
        self.max_orders_per_day = int(_number(env.get("MT5_MAX_ORDERS_PER_DAY"), Decimal(10)))
        raw = _given(env.get("MT5_ALLOWED_SYMBOLS")) or ""
        self.allowed_symbols = [s.strip() for s in raw.split(",") if s.strip()]
        self.max_daily_loss_percent = _number(env.get("MT5_MAX_DAILY_LOSS_PERCENT"), Decimal(5))
        self.max_open_positions = int(_number(env.get("MT5_MAX_OPEN_POSITIONS"), Decimal(5)))
        # The master switch of unattended trading; each strategy says who executes it.
        self.unattended_trading = _flag(env.get("MT5_UNATTENDED_TRADING"), False)
        # An unattended run: unattended_trading is on AND this server was started by the plugin's
        # runner (scripts/autotrade.sh), which alone sets MT5_AUTONOMOUS_RUN.
        self.autonomous_run = self.unattended_trading and _given(env.get("MT5_AUTONOMOUS_RUN")) == "1"
        self.stop_file = _given(env.get("MT5_STOP_FILE"))
        self.library = library.base_dir(env)

    def stopped(self):
        return bool(self.stop_file) and os.path.exists(self.stop_file)

    def public(self):
        return {
            "allow_trading": self.allow_trading,
            "allow_live": self.allow_live,
            "require_stop_loss": self.require_stop_loss,
            "max_volume": str(self.max_volume),
            "max_orders_per_day": self.max_orders_per_day,
            "allowed_symbols": self.allowed_symbols or "any",
            "max_daily_loss_percent": str(self.max_daily_loss_percent),
            "max_open_positions": self.max_open_positions,
            "unattended_trading": self.unattended_trading,
            "autonomous_run": self.autonomous_run,
            "stop_file_present": self.stopped(),
        }


def _given(raw):
    """None for a value Claude Code did not fill in (empty, or a ${...} placeholder left as is)."""
    if raw is None or not raw.strip() or raw.strip().startswith("${"):
        return None
    return raw.strip()


def _flag(raw, default):
    raw = _given(raw)
    if raw is None:
        return default
    return raw.lower() in ("1", "true", "yes", "on")


def _number(raw, default):
    try:
        value = Decimal(_given(raw))
    except (TypeError, InvalidOperation):
        return default
    return value if value.is_finite() and value > 0 else default


def trading_gate(lib):
    """The settings, account and environment, once every condition for trading holds."""
    settings = Settings()
    if not settings.allow_trading:
        raise ToolError("TRADING_OFF", "Trading is off in the mt5 plugin's settings, so nothing was sent. Only the user can turn it on: /plugin → mt5 → configure → allow_trading, then restart Claude Code. Until then Claude can read the account and prices, and preview orders.")
    acc = account_or_fail(lib)
    environment = ENVIRONMENTS.get(acc.trade_mode, "unknown")
    if environment == "unknown":
        raise ToolError("LIVE_REFUSED", "MT5 did not say whether this account is demo or live, so it is treated as live and refused.")
    if environment == "live" and not settings.allow_live:
        raise ToolError("LIVE_REFUSED", f"Account {acc.login} is a LIVE account, and live trading is off in the mt5 plugin's settings (allow_live). Nothing was sent.")
    if not acc.trade_allowed:
        raise ToolError("ACCOUNT_READ_ONLY", setup_step(
            "This login cannot trade: it was probably made with the investor (read-only) password, or the broker disabled trading on the account.",
            "`mt5 login` again with the account's main (master) password.",
            WINDOWS_LOGIN + " Use the account's main (master) password."))
    if not lib.terminal_info().trade_allowed:
        raise ToolError("AUTOTRADING_DISABLED", setup_step(
            "Algo Trading is off in MT5, so MT5 refuses orders from programs. Nothing was sent.",
            "click the Algo Trading button in MT5's toolbar so it turns green, or run `mt5 login`, which turns it on.",
            "click the Algo Trading button in MT5's toolbar so it turns green."))
    return settings, acc, environment


def arg_side(args):
    side = args.get("side")
    if side not in ("buy", "sell"):
        raise ToolError("INVALID_REQUEST", "side must be buy or sell.")
    return side


def arg_decimal(args, name, required=True):
    raw = args.get(name)
    if raw is None:
        if required:
            raise ToolError("INVALID_REQUEST", f"{name} is required.")
        return None
    if isinstance(raw, bool):
        raise ToolError("INVALID_REQUEST", f"{name} must be a number.")
    try:
        value = Decimal(str(raw))
    except InvalidOperation:
        raise ToolError("INVALID_REQUEST", f"{name} must be a number.")
    if not value.is_finite() or value <= 0:
        raise ToolError("INVALID_REQUEST", f"{name} must be a positive number.")
    return value


def arg_ticket(args, name="ticket"):
    value = args.get(name)
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ToolError("INVALID_REQUEST", f"{name} must be a ticket number (a positive whole number).")
    return value


def arg_request_id(args):
    request_id = args.get("request_id")
    if not isinstance(request_id, str) or not REQUEST_ID_RE.match(request_id):
        raise ToolError("INVALID_REQUEST", "request_id is required: 6 to 24 letters, digits or dashes, new for each new order and the same when retrying it.")
    return "cl:" + request_id


def check_symbol_allowed(settings, symbol):
    if settings.allowed_symbols and symbol not in settings.allowed_symbols:
        raise ToolError("SYMBOL_NOT_ALLOWED", f"{symbol} is not in the plugin's allowed_symbols ({', '.join(settings.allowed_symbols)}).")


def check_volume(volume, info, settings, limit=True):
    if limit and volume > settings.max_volume:
        raise ToolError("VOLUME_LIMIT", f"{volume} lots is over the plugin's max_volume of {settings.max_volume} lots. Do not split the order to get around it.")
    low, high, step = (Decimal(str(x)) for x in (info.volume_min, info.volume_max, info.volume_step))
    if volume < low or volume > high:
        raise ToolError("INVALID_VOLUME", f"Volume must be from {low} to {high} lots for {info.name}.")
    if step > 0 and (volume - low) % step != 0:
        raise ToolError("INVALID_VOLUME", f"Volume must be a multiple of {step} lots for {info.name}.")


def check_stops(side, entry, stop_loss, take_profit, info, settings, required=True):
    """Stops on the right side of the entry price, and far enough from it for the broker."""
    if stop_loss is None and required and settings.require_stop_loss:
        raise ToolError("STOP_LOSS_REQUIRED", "A stop loss is required by the plugin's settings (require_stop_loss).")
    gap = Decimal(str(info.trade_stops_level)) * Decimal(str(info.point))
    entry = Decimal(str(entry))
    if stop_loss is not None:
        if (side == "buy" and stop_loss >= entry) or (side == "sell" and stop_loss <= entry):
            raise ToolError("INVALID_STOPS", f"For a {side}, the stop loss must be {'below' if side == 'buy' else 'above'} {entry}.")
        if abs(entry - stop_loss) < gap:
            raise ToolError("INVALID_STOPS", f"The stop loss must be at least {gap} from {entry} for {info.name}.")
    if take_profit is not None:
        if (side == "buy" and take_profit <= entry) or (side == "sell" and take_profit >= entry):
            raise ToolError("INVALID_STOPS", f"For a {side}, the take profit must be {'above' if side == 'buy' else 'below'} {entry}.")
        if abs(take_profit - entry) < gap:
            raise ToolError("INVALID_STOPS", f"The take profit must be at least {gap} from {entry} for {info.name}.")


def filling_for(info):
    mode = getattr(info, "filling_mode", 0)
    if mode & 1:
        return FILLING_FOK
    if mode & 2:
        return FILLING_IOC
    return FILLING_RETURN


def recent_window():
    now = datetime.datetime.now()
    return now - datetime.timedelta(days=3), now + datetime.timedelta(days=1)


def plugin_magic(magic):
    """Orders this plugin opened: by hand through a chat (MAGIC_OPEN) or by a strategy."""
    return magic == MAGIC_OPEN or library.is_strategy_magic(magic)


def opened_in_last_day(lib, broker_now, magic=None):
    """Orders opened in the last 24 hours: all of this plugin's, or one strategy's (magic)."""
    since = broker_now - 86400
    mine = (lambda m: m == magic) if magic is not None else plugin_magic
    done = [o for o in rows(lib.history_orders_get(*recent_window())) if mine(o["magic"]) and o["time_setup"] >= since]
    active = [o for o in rows(lib.orders_get()) if mine(o["magic"]) and o["time_setup"] >= since]
    return len(done) + len(active)


def check_daily_limit(lib, settings, broker_now):
    count = opened_in_last_day(lib, broker_now)
    if count >= settings.max_orders_per_day:
        raise ToolError("DAILY_LIMIT", f"{count} orders were opened through this plugin in the last 24 hours, the plugin's max_orders_per_day. Closing, stop changes and cancels are still allowed.")


def day_result(lib, acc, broker_now):
    """Today's result (broker day): closed trades since midnight plus open positions' floating
    profit, and the balance the day started with."""
    midnight = broker_now - broker_now % 86400
    realized = sum(
        d["profit"] + d["commission"] + d["swap"] + d.get("fee", 0.0)
        for d in rows(lib.history_deals_get(*recent_window()))
        if d["time"] >= midnight and d["type"] in (0, 1)
    )
    floating = acc.equity - acc.balance
    cents = Decimal("0.01")
    return Decimal(str(realized + floating)).quantize(cents), Decimal(str(acc.balance - realized)).quantize(cents)


def opening_blockers(lib, acc, settings, broker_now):
    """Limits on opening anything new that closing, stop changes and cancels never meet:
    the stop file, max_open_positions and max_daily_loss_percent. [(code, message), ...]"""
    out = []
    if settings.stopped():
        out.append(("STOPPED", f"The stop file {settings.stop_file} exists: no new orders until the user removes it. Closing, stop changes and cancels are still allowed."))
    open_now = len(rows(lib.positions_get()))
    if open_now >= settings.max_open_positions:
        out.append(("POSITION_LIMIT", f"{open_now} positions are open, the plugin's max_open_positions. Close one before opening another."))
    result, start = day_result(lib, acc, broker_now)
    limit = (start * settings.max_daily_loss_percent / 100).quantize(Decimal("0.01"))
    if start > 0 and -result >= limit:
        out.append(("DAILY_LOSS_LIMIT", f"Today's result is {result} {acc.currency} (closed and open trades), at or past the plugin's max_daily_loss_percent of {settings.max_daily_loss_percent}% ({limit} {acc.currency}). No new orders until the next broker day; closing, stop changes and cancels are still allowed."))
    return out


def find_request(lib, tag):
    """Where an earlier order with this request tag went, so a retry never sends it twice."""
    for o in rows(lib.orders_get()):
        if o["comment"] == tag:
            return {"already_sent": True, "as": "pending_order", "ticket": o["ticket"]}
    for p in rows(lib.positions_get()):
        if p["comment"] == tag:
            return {"already_sent": True, "as": "position", "ticket": p["ticket"]}
    for o in rows(lib.history_orders_get(*recent_window())):
        if o["comment"] == tag and plugin_magic(o["magic"]):
            return {"already_sent": True, "as": "order", "ticket": o["ticket"], "note": "That order is no longer open (filled and closed, cancelled or rejected): see get_history."}
    return None


# ---------------------------------------------------------------- strategies

def library_call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except library.LibraryError as err:
        raise ToolError(err.code, err.message)
    except OSError as err:
        raise ToolError("LIBRARY_ERROR", f"The strategy library could not be read or written ({err}).")


def open_counts(lib):
    positions, orders = rows(lib.positions_get()), rows(lib.orders_get())
    out = {"positions_by_magic": {}, "orders_by_magic": {}, "all_by_magic": {}, "by_symbol_magic": {}}
    for kind, items in (("positions_by_magic", positions), ("orders_by_magic", orders)):
        for item in items:
            magic = item["magic"]
            out[kind][magic] = out[kind].get(magic, 0) + 1
            out["all_by_magic"][magic] = out["all_by_magic"].get(magic, 0) + 1
            key = (item["symbol"], magic)
            out["by_symbol_magic"][key] = out["by_symbol_magic"].get(key, 0) + 1
    return out


def strategy_for_order(lib, settings, args, symbol, broker_now):
    """The strategy an opening order belongs to, checked against the library: (meta or None, magic).
    No strategy: an order placed by hand through a chat (refused in unattended runs)."""
    sid = args.get("strategy")
    if sid is None:
        if settings.autonomous_run:
            raise ToolError("STRATEGY_REQUIRED", "In an unattended run every order names its strategy (the strategy argument).")
        return None, MAGIC_OPEN
    meta = library_call(library.get, settings.library, sid)
    if meta["status"] != "active":
        extra = ": it opens nothing new and only manages its open positions until they are closed" if meta["status"] == "finishing" else ""
        raise ToolError("STRATEGY_NOT_ACTIVE", f"Strategy {sid} is {meta['status']}{extra}. Only an active strategy opens trades.")
    if meta["executor"] != "claude":
        raise ToolError("STRATEGY_NOT_CLAUDE", f"Strategy {sid} is executed by a robot, not by Claude.")
    if symbol not in meta["symbols"]:
        raise ToolError("SYMBOL_NOT_IN_STRATEGY", f"{symbol} is not one of strategy {sid}'s symbols ({', '.join(meta['symbols'])}).")
    counts = open_counts(lib)
    busy = library_call(library.symbol_busy, settings.library, sid, symbol, counts["by_symbol_magic"])
    if busy:
        raise ToolError("SYMBOL_BUSY", f"{symbol} still has open trades of strategy {busy}, which is finishing. Strategy {sid} opens trades on {symbol} once those are closed.")
    limits = meta.get("limits", {})
    if "max_positions" in limits and counts["positions_by_magic"].get(meta["magic"], 0) >= limits["max_positions"]:
        raise ToolError("STRATEGY_POSITION_LIMIT", f"Strategy {sid} already has {limits['max_positions']} open positions, its max_positions.")
    if "max_trades_per_day" in limits and opened_in_last_day(lib, broker_now, meta["magic"]) >= limits["max_trades_per_day"]:
        raise ToolError("STRATEGY_DAILY_LIMIT", f"Strategy {sid} opened {limits['max_trades_per_day']} trades in the last 24 hours, its max_trades_per_day.")
    return meta, meta["magic"]


def check_strategy_risk(meta, summary, acc):
    limit = (meta or {}).get("limits", {}).get("risk_percent")
    loss = summary.get("loss_at_stop_loss")
    if limit is not None and isinstance(loss, (int, float)) and -loss > acc.balance * limit / 100:
        raise ToolError("STRATEGY_RISK_LIMIT", f"This order risks {-loss:.2f} {acc.currency} at its stop loss, over strategy {meta['id']}'s risk_percent of {limit}% ({acc.balance * limit / 100:.2f} {acc.currency}). Use a smaller volume or a closer stop.")


def own_in_unattended_run(settings, magic, what):
    """In an unattended run Claude only manages what its own Claude strategies opened."""
    if not settings.autonomous_run:
        return
    meta = library_call(library.by_magic, settings.library).get(magic)
    if not meta or meta["executor"] != "claude" or meta["status"] not in ("active", "finishing"):
        owner = f"strategy {meta['id']} ({meta['status']})" if meta else ("a trade placed by hand" if magic == MAGIC_OPEN else "something outside the plugin's strategies")
        raise ToolError("NOT_YOURS", f"{what} belongs to {owner}. In an unattended run Claude only manages positions and orders of its active or finishing strategies.")


def risk_of(lib, side, symbol, volume, entry, stop_loss, take_profit):
    order_type = 0 if side == "buy" else 1
    out = {"margin": lib.order_calc_margin(order_type, symbol, float(volume), float(entry))}
    if stop_loss is not None:
        out["loss_at_stop_loss"] = lib.order_calc_profit(order_type, symbol, float(volume), float(entry), float(stop_loss))
    if take_profit is not None:
        out["profit_at_take_profit"] = lib.order_calc_profit(order_type, symbol, float(volume), float(entry), float(take_profit))
    return {k: (round(v, 2) if isinstance(v, float) else v) for k, v in out.items()}


def send(lib, request):
    """order_check, then order_send. Returns the result, or raises with the broker's reason."""
    check = lib.order_check(request)
    if check is None:
        code, message = _last_error()
        raise ToolError("CHECK_FAILED", f"MT5 could not check the order ({code}: {message}). Nothing was sent.")
    if check.retcode != 0:
        code, message = RETCODE_ERRORS.get(check.retcode, ("ORDER_REJECTED", "MT5's check refused the order."))
        raise ToolError(code, f"{message} ({check.retcode}: {check.comment}). Nothing was sent.")
    result = lib.order_send(request)
    if result is None:
        code, message = _last_error()
        raise ToolError("OUTCOME_UNKNOWN", f"MT5 gave no answer ({code}: {message}). The order may or may not have gone through: check list_positions and list_orders before anything else. A retry with the same request_id is refused if it did.")
    if result.retcode not in RETCODE_OK:
        code, message = RETCODE_ERRORS.get(result.retcode, ("ORDER_REJECTED", "The broker refused the order."))
        raise ToolError(code, f"{message} ({result.retcode}: {result.comment})")
    return {
        "status": RETCODE_OK[result.retcode],
        "order": result.order,
        "deal": result.deal or None,
        "volume": result.volume,
        "price": result.price or None,
        "broker_comment": result.comment,
    }


def market_price(lib, symbol, side):
    tick = lib.symbol_info_tick(symbol)
    if tick is None or not tick.bid or not tick.ask:
        raise ToolError("NO_PRICE", f"No current price for {symbol}: the market may be closed. Nothing was sent.")
    return (tick.ask if side == "buy" else tick.bid), tick


def plan_order(lib, args, settings, pending):
    """Everything an opening order needs, checked: shared by preview_order and the two place tools."""
    symbol = arg_symbol(args)
    side = arg_side(args)
    volume = arg_decimal(args, "volume")
    stop_loss = arg_decimal(args, "stop_loss", required=False)
    take_profit = arg_decimal(args, "take_profit", required=False)
    check_symbol_allowed(settings, symbol)
    info = ensure_symbol(lib, symbol)
    if SYMBOL_TRADE_MODES.get(info.trade_mode) != "full":
        raise ToolError("TRADING_DISABLED", f"{symbol} is not open for new trades at this broker (trade mode {SYMBOL_TRADE_MODES.get(info.trade_mode, info.trade_mode)}).")
    check_volume(volume, info, settings)
    market, tick = market_price(lib, symbol, side)
    request = {
        "symbol": symbol,
        "volume": float(volume),
        "sl": float(stop_loss) if stop_loss else 0.0,
        "tp": float(take_profit) if take_profit else 0.0,
        "magic": MAGIC_OPEN,
        "type_filling": filling_for(info),
        "type_time": TIME_GTC,
    }
    if pending:
        kind = args.get("kind")
        if kind not in ("limit", "stop"):
            raise ToolError("INVALID_REQUEST", "kind must be limit or stop.")
        entry = arg_decimal(args, "price")
        below = (side == "buy") == (kind == "limit")  # buy limit and sell stop sit below the market
        reference = Decimal(str(tick.ask if side == "buy" else tick.bid))
        if (below and entry >= reference) or (not below and entry <= reference):
            raise ToolError("INVALID_PRICE", f"A {side} {kind} must be {'below' if below else 'above'} the current price {reference}.")
        request.update(action=ACTION_PENDING, type=PENDING_TYPES[(side, kind)], price=float(entry), type_filling=FILLING_RETURN)
        expires = args.get("expires_in_hours")
        if expires is not None:
            hours = arg_int(args, "expires_in_hours", 24, 1, 24 * 30)
            request.update(type_time=TIME_SPECIFIED, expiration=int(tick.time) + hours * 3600)
    else:
        entry = Decimal(str(market))
        request.update(action=ACTION_DEAL, type=0 if side == "buy" else 1, price=float(market), deviation=DEVIATION_POINTS)
    check_stops(side, entry, stop_loss, take_profit, info, settings)
    summary = {
        "symbol": symbol,
        "side": side,
        "kind": args.get("kind", "market") if pending else "market",
        "volume": str(volume),
        "price": float(entry),
        "stop_loss": float(stop_loss) if stop_loss else None,
        "take_profit": float(take_profit) if take_profit else None,
    }
    summary.update(risk_of(lib, side, symbol, volume, entry, stop_loss, take_profit))
    return request, summary, int(tick.time)


def preview_order(args):
    lib = mt5()
    settings = Settings()
    acc = account_or_fail(lib)
    environment = ENVIRONMENTS.get(acc.trade_mode, "unknown")
    pending = args.get("kind") is not None
    request, summary, broker_now = plan_order(lib, args, settings, pending)
    check = lib.order_check(request)
    blockers = []
    try:
        meta, _ = strategy_for_order(lib, settings, args, summary["symbol"], broker_now)
        check_strategy_risk(meta, summary, acc)
    except ToolError as err:
        blockers.append(err.message)
    if not settings.allow_trading:
        blockers.append("allow_trading is off in the plugin's settings")
    if environment != "demo" and environment != "contest" and not settings.allow_live:
        blockers.append(f"this is a {environment.upper()} account and allow_live is off")
    if not acc.trade_allowed:
        blockers.append("this login cannot trade (investor password?)")
    if opened_in_last_day(lib, broker_now) >= settings.max_orders_per_day:
        blockers.append("max_orders_per_day is reached")
    blockers.extend(message for _, message in opening_blockers(lib, acc, settings, broker_now))
    if check is not None and check.retcode != 0:
        blockers.append(f"MT5's check refused it: {check.comment}")
    return {
        "sent": False,
        "account": {"login": acc.login, "environment": environment, "currency": acc.currency, "free_margin": acc.margin_free},
        "order": summary,
        "free_margin_after": round(check.margin_free, 2) if check is not None else None,
        "can_send": not blockers,
        "blockers": blockers,
        "settings": settings.public(),
    }


def place_order(args, pending):
    lib = mt5()
    settings, acc, environment = trading_gate(lib)
    tag = arg_request_id(args)
    earlier = find_request(lib, tag)
    if earlier:
        return dict(earlier, note=earlier.get("note", "An order with this request_id was already sent; it was not sent again."))
    request, summary, broker_now = plan_order(lib, args, settings, pending)
    check_daily_limit(lib, settings, broker_now)
    for code, message in opening_blockers(lib, acc, settings, broker_now):
        raise ToolError(code, message)
    meta, magic = strategy_for_order(lib, settings, args, summary["symbol"], broker_now)
    check_strategy_risk(meta, summary, acc)
    request.update(comment=tag, magic=magic)
    result = send(lib, request)
    return {"account": {"login": acc.login, "environment": environment}, "strategy": meta["id"] if meta else None, "order": summary, "result": result}


def place_market_order(args):
    return place_order(args, pending=False)


def place_pending_order(args):
    return place_order(args, pending=True)


def position_or_fail(lib, ticket):
    found = lib.positions_get(ticket=ticket)
    if not found:
        raise ToolError("POSITION_NOT_FOUND", f"No open position {ticket}. Use list_positions for the tickets.")
    return found[0]


def close_position(args):
    lib = mt5()
    settings, acc, environment = trading_gate(lib)
    position = position_or_fail(lib, arg_ticket(args))
    own_in_unattended_run(settings, position.magic, f"Position {position.ticket}")
    info = ensure_symbol(lib, position.symbol)
    volume = arg_decimal(args, "volume", required=False) or Decimal(str(position.volume))
    if volume > Decimal(str(position.volume)):
        raise ToolError("INVALID_VOLUME", f"Position {position.ticket} has only {position.volume} lots.")
    check_volume(volume, info, settings, limit=False)
    side = "sell" if position.type == 0 else "buy"
    price, _ = market_price(lib, position.symbol, side)
    result = send(lib, {
        "action": ACTION_DEAL, "symbol": position.symbol, "volume": float(volume), "type": 1 if side == "sell" else 0,
        "position": position.ticket, "price": price, "deviation": DEVIATION_POINTS, "magic": MAGIC_MANAGE,
        "comment": "cl:close", "type_filling": filling_for(info), "type_time": TIME_GTC,
    })
    return {"account": {"login": acc.login, "environment": environment}, "closed": {"ticket": position.ticket, "symbol": position.symbol, "volume": str(volume), "of": position.volume}, "result": result}


def modify_position(args):
    lib = mt5()
    settings, acc, environment = trading_gate(lib)
    position = position_or_fail(lib, arg_ticket(args))
    own_in_unattended_run(settings, position.magic, f"Position {position.ticket}")
    if "stop_loss" not in args and "take_profit" not in args:
        raise ToolError("INVALID_REQUEST", "Give stop_loss, take_profit or both (null removes one).")
    current_sl = Decimal(str(position.sl)) if position.sl else None
    current_tp = Decimal(str(position.tp)) if position.tp else None
    stop_loss = arg_decimal(args, "stop_loss", required=False) if "stop_loss" in args else current_sl
    take_profit = arg_decimal(args, "take_profit", required=False) if "take_profit" in args else current_tp
    if stop_loss is None and settings.require_stop_loss:
        raise ToolError("STOP_LOSS_REQUIRED", "Removing the stop loss is refused while require_stop_loss is on in the plugin's settings.")
    info = ensure_symbol(lib, position.symbol)
    side = "buy" if position.type == 0 else "sell"
    # A buy is closed at the bid and a sell at the ask: stops are measured from that price.
    tick = lib.symbol_info_tick(position.symbol)
    reference = tick.bid if side == "buy" else tick.ask
    check_stops(side, reference, stop_loss, take_profit, info, settings, required=False)
    result = send(lib, {
        "action": ACTION_SLTP, "symbol": position.symbol, "position": position.ticket,
        "sl": float(stop_loss) if stop_loss else 0.0, "tp": float(take_profit) if take_profit else 0.0, "magic": MAGIC_MANAGE,
    })
    return {
        "account": {"login": acc.login, "environment": environment},
        "position": position.ticket,
        "stop_loss": {"was": float(current_sl) if current_sl else None, "now": float(stop_loss) if stop_loss else None},
        "take_profit": {"was": float(current_tp) if current_tp else None, "now": float(take_profit) if take_profit else None},
        "result": result,
    }


def cancel_order(args):
    lib = mt5()
    settings, acc, environment = trading_gate(lib)
    ticket = arg_ticket(args)
    found = lib.orders_get(ticket=ticket)
    if not found:
        raise ToolError("ORDER_NOT_FOUND", f"No pending order {ticket}. Use list_orders for the tickets.")
    own_in_unattended_run(settings, found[0].magic, f"Pending order {ticket}")
    result = send(lib, {"action": ACTION_REMOVE, "order": ticket, "magic": MAGIC_MANAGE})
    return {"account": {"login": acc.login, "environment": environment}, "cancelled": ticket, "symbol": found[0].symbol, "result": result}


def trading_settings(args):
    return Settings().public()


def not_in_unattended_run(settings, what):
    if settings.autonomous_run:
        raise ToolError("NOT_IN_UNATTENDED_RUN", f"{what} is for the user, in a chat: an unattended run never changes the strategy library.")


def list_strategies(args):
    settings = Settings()
    include_text = args.get("include_text", False)
    ids = args.get("ids")
    if not isinstance(include_text, bool) or (ids is not None and not (isinstance(ids, list) and all(isinstance(i, str) for i in ids))):
        raise ToolError("INVALID_REQUEST", "include_text is true or false; ids is a list of strategy ids.")
    counts, settled = None, []
    try:
        counts = open_counts(mt5())
    except ToolError:
        pass  # MT5 not ready: list the library without open trades
    if counts is not None:
        settled = library_call(library.settle, settings.library, counts["all_by_magic"])
    items = library_call(library.load_all, settings.library, include_text)
    if ids:
        items = [m for m in items if m["id"] in ids]
    for meta in items:
        if include_text and meta.get("robot"):
            meta["robot_code"] = library_call(library.robot_code, settings.library, meta["id"])
        if ids and meta["executor"] == "robot":
            meta["backtests"] = library_call(library.backtests, settings.library, meta["id"])
        meta["open_positions"] = counts["positions_by_magic"].get(meta["magic"], 0) if counts else None
        meta["open_orders"] = counts["orders_by_magic"].get(meta["magic"], 0) if counts else None
    return {
        "strategies": items,
        "finished_now": settled,
        "unattended_trading": settings.unattended_trading,
        "note": "One active strategy per symbol. A finishing strategy opens nothing new and manages its open trades until they are closed. Trades carry the strategy's magic number; trades placed by hand through a chat carry %d." % MAGIC_OPEN,
    }


def save_strategy(args):
    settings = Settings()
    not_in_unattended_run(settings, "Saving a strategy")
    meta, changed = library_call(
        library.save, settings.library, args.get("id"), text=args.get("text"), name=args.get("name"),
        executor=args.get("executor"), symbols=args.get("symbols"), timeframe=args.get("timeframe"), limits=args.get("limits"),
    )
    if not changed:
        note = "Nothing changed."
    elif meta["status"] in ("active", "finishing"):
        note = f"Saved ({', '.join(changed)}): it applies from the strategy's next check."
    else:
        note = f"Saved ({', '.join(changed)}). It is {meta['status']}: it trades only once activated (set_strategy_status, or mt5 strategy activate {meta['id']})."
    return {"strategy": meta, "changed": changed, "note": note}


def set_strategy_status(args):
    settings = Settings()
    not_in_unattended_run(settings, "Changing a strategy's status")
    before = library_call(library.get, settings.library, args.get("id"))
    if library.WINDOWS and args.get("status") == "active":
        raise ToolError("NOT_ON_WINDOWS_YET", "Strategies cannot trade on their own on Windows yet: the plugin's background runner needs Linux (an Ubuntu VPS works). "
                        "On Windows, Claude can still read the account, trade when the user confirms each order, and write, compile and backtest robots.")
    robot = before["executor"] == "robot"
    terminal = None
    if robot:
        lib = mt5()
        terminal = lib.terminal_info()
        if args.get("status") == "active" and library.robot_tested(before):
            compiled_with = before["robot"].get("limits")
            if compiled_with != robots.limits_of(before, settings):
                raise ToolError("LIMITS_CHANGED", f"The plugin's settings or the strategy's limits changed since robot version {before['robot']['version']} was compiled, and a robot keeps the limits it was compiled with. Compile it again (compile_robot, same code) and backtest it, then activate it.")
    meta, note = library_call(library.set_status, settings.library, args.get("id"), args.get("status"))
    out = {"strategy": meta, "note": note}
    if robot:
        if meta["status"] == "active":
            library_call(robots.put_live, terminal, meta)
        elif meta["status"] == "finishing":
            library_call(robots.set_finishing, terminal, meta["id"], True)
        out["note"] += " MT5 restarts by itself with the change within a minute if the runner is installed (mt5 autotrade install); otherwise run: mt5 robots apply (MT5 restarts, about 2 minutes; positions stay at the broker)."
    if meta["status"] == "finishing":
        try:
            lib = mt5()
            out["its_open_positions"] = [p["ticket"] for p in rows(lib.positions_get()) if p["magic"] == meta["magic"]]
            out["its_pending_orders"] = [o["ticket"] for o in rows(lib.orders_get()) if o["magic"] == meta["magic"]]
            if not out["its_open_positions"] and not out["its_pending_orders"]:
                library_call(library.settle, settings.library, {})
                out["strategy"] = library_call(library.get, settings.library, meta["id"])
                out["note"] = f"{meta['id']} had no open trades: it is {out['strategy']['status']} now."
        except ToolError:
            out["its_open_positions"] = None  # MT5 not ready: it finishes when its trades are seen closed
    if not settings.unattended_trading and meta["status"] == "active":
        out["note"] += " Unattended trading is off (the plugin's unattended_trading setting), so nothing runs until the user turns it on."
    return out


def compile_robot(args):
    settings = Settings()
    not_in_unattended_run(settings, "Compiling a robot")
    lib = mt5()
    terminal = lib.terminal_info()
    if terminal is None:
        raise ToolError("MT5_NOT_CONNECTED", "MT5 did not say where it is installed.")
    code = args.get("code")
    library_call(robots.check_code, code)
    meta, version, _ = library_call(library.save_robot_code, settings.library, args.get("id"), code)
    result = library_call(robots.compile_robot, terminal, meta, code, settings)
    meta = library_call(library.mark_compiled, settings.library, meta["id"], version, result["ok"], len(result["warnings"]), robots.limits_of(meta, settings))
    note = (f"Compiled: robot version {version} of {meta['id']}. Next: backtest_robot." if result["ok"]
            else f"Not compiled: fix the errors (line numbers are those of your code) and call compile_robot again. Robot version {version} is kept, but not usable.")
    return {"strategy": meta["id"], "robot_version": version, "ok": result["ok"], "errors": result["errors"], "warnings": result["warnings"], "status": meta["status"], "note": note}


def backtest_robot(args):
    settings = Settings()
    not_in_unattended_run(settings, "Backtesting a robot")
    lib = mt5()
    acc = account_or_fail(lib)
    terminal = lib.terminal_info()
    meta = library_call(library.get, settings.library, args.get("id"))
    if meta["executor"] != "robot":
        raise ToolError("NOT_A_ROBOT", f"Strategy {meta['id']} is executed by Claude: only robot strategies are backtested.")
    if not library.robot_ready(meta):
        raise ToolError("NOT_COMPILED", f"Strategy {meta['id']}'s robot is not compiled for its current rules (v{meta['version']}): compile_robot first.")
    today = datetime.date.today()
    end = library_call(robots.parse_day, args.get("to", today.isoformat()), "to")
    start = library_call(robots.parse_day, args.get("from", (end - datetime.timedelta(days=180)).isoformat()), "from")
    if not start < end <= today + datetime.timedelta(days=1) or (end - start).days > 3660:
        raise ToolError("INVALID_REQUEST", "from must be before to, to not in the future, and at most 10 years apart.")
    symbol = args.get("symbol") or meta["symbols"][0]
    if symbol not in meta["symbols"]:
        raise ToolError("SYMBOL_NOT_IN_STRATEGY", f"{symbol} is not one of the strategy's symbols ({', '.join(meta['symbols'])}).")
    model = args.get("model", "ohlc_m1")
    if model not in robots.MODELS:
        raise ToolError("INVALID_REQUEST", f"model is one of {', '.join(robots.MODELS)}.")
    deposit = args.get("deposit") or round(acc.balance) or 10000
    if isinstance(deposit, bool) or not isinstance(deposit, (int, float)) or not 10 <= deposit <= 100000000:
        raise ToolError("INVALID_REQUEST", "deposit is a number from 10 to 100000000.")
    ensure_symbol(lib, symbol)

    def first_day():
        utc = datetime.timezone.utc
        days = rows(lib.copy_rates_range(symbol, lib.TIMEFRAME_D1, datetime.datetime(start.year, start.month, start.day, tzinfo=utc),
                                         datetime.datetime(end.year, end.month, end.day, tzinfo=utc)))
        return datetime.datetime.fromtimestamp(int(days[0]["time"]), utc).date() if days else None

    send_progress("Checking the price history")
    result = library_call(robots.backtest, terminal, acc, meta, symbol, start, end, model, int(deposit), progress=send_progress,
                          timings=library.timings(settings.library), first_day=first_day)
    meta = library_call(library.record_backtest, settings.library, meta["id"], result)
    result.update(strategy=meta["id"], status=meta["status"], robot_version=meta["robot"]["version"], rules_version=meta["version"],
                  note="A backtest is the past, with the tester's assumptions (spread, fills): it does not predict results. Few trades say little. Compare versions with list_strategies (ids).")
    return result


def _schema(properties=None, required=()):
    return {"type": "object", "properties": properties or {}, "required": list(required), "additionalProperties": False}


SYMBOL_PROP = {"type": "string", "description": "The broker's symbol, for example EURUSD (some brokers add a suffix such as EURUSD.m)."}
READ_ONLY = {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": True}
VOLUME_PROP = {"type": ["number", "string"], "description": "Lots, for example 0.01 (a micro lot) or \"0.10\"."}
MARKET_PROPS = {
    "symbol": SYMBOL_PROP,
    "side": {"type": "string", "enum": ["buy", "sell"]},
    "volume": VOLUME_PROP,
    "stop_loss": {"type": "number", "description": "Stop loss price. Required unless the user turned off require_stop_loss."},
    "take_profit": {"type": "number", "description": "Take profit price (optional)."},
}
ORDER_PROPS = dict(
    MARKET_PROPS,
    kind={"type": "string", "enum": ["limit", "stop"], "description": "Pending orders only: limit (buy below / sell above the market) or stop (buy above / sell below)."},
    price={"type": "number", "description": "Pending orders only: the price the order waits for."},
    expires_in_hours={"type": "integer", "minimum": 1, "maximum": 720, "description": "Pending orders only: cancel after this many hours. Left out: until cancelled."},
)
STRATEGY_PROP = {"type": "string", "pattern": "^[a-z0-9][a-z0-9-]{1,30}$", "description": "The id of the active strategy this order belongs to (list_strategies). Required in unattended runs; leave it out for a trade the user asks for by hand in a chat."}
STRATEGY_ID = {"type": "string", "pattern": "^[a-z0-9][a-z0-9-]{1,30}$", "description": "The strategy's id: 2 to 31 lowercase letters, digits or dashes, for example trend-eurusd."}
REQUEST_ID_PROP = {"type": "string", "pattern": "^[A-Za-z0-9-]{6,24}$", "description": "A new id for each new order (6-24 letters, digits, dashes). Retrying the same order? Send the SAME id: the server will not send it twice."}

TOOLS = {
    "terminal_status": (terminal_status, "Whether the MT5 terminal is running, connected to the broker and logged in, and whether the account is demo, contest or live. Call this first.", _schema()),
    "get_account": (get_account, "The logged-in MT5 account: environment (demo/contest/live), balance, equity, margin, free margin, margin level, leverage, currency.", _schema()),
    "list_positions": (list_positions, "Open positions, optionally for one symbol: ticket, side, volume, prices, stop loss, take profit and profit. Times are broker server time.", _schema({"symbol": SYMBOL_PROP})),
    "list_orders": (list_orders, "Pending (limit and stop) orders, optionally for one symbol. Times are broker server time.", _schema({"symbol": SYMBOL_PROP})),
    "get_quote": (get_quote, "The current bid/ask, spread and trading rules (lot sizes, whether trading is allowed) of one symbol.", _schema({"symbol": SYMBOL_PROP}, ["symbol"])),
    "get_candles": (get_candles, "Recent OHLC candles of a symbol, oldest first. Times are broker server time.", _schema({
        "symbol": SYMBOL_PROP,
        "timeframe": {"type": "string", "enum": list(TIMEFRAMES), "default": "H1"},
        "count": {"type": "integer", "minimum": 1, "maximum": 1000, "default": 100},
    }, ["symbol"])),
    "get_indicators": (get_indicators, "Exact indicator values on CLOSED candles (the forming one is left out), computed like MT5's built-in indicators: sma, ema, rsi, atr, macd, bollinger, highest (highest high), lowest (lowest low). Use this instead of computing indicators from get_candles yourself. Returns the last N closed candles and each indicator lined up with them, oldest first.", _schema({
        "symbol": SYMBOL_PROP,
        "timeframe": {"type": "string", "enum": list(TIMEFRAMES), "default": "H1"},
        "indicators": {"type": "array", "minItems": 1, "maxItems": 10, "description": "For example [{\"name\": \"ema\", \"period\": 50}, {\"name\": \"rsi\", \"period\": 14}, {\"name\": \"macd\"}, {\"name\": \"bollinger\", \"period\": 20, \"deviations\": 2}]. Defaults: rsi and atr 14, bollinger 20 and 2, macd 12/26/9, others 20.", "items": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "enum": list(INDICATORS)},
                "period": {"type": "integer", "minimum": 1, "maximum": 500},
                "fast": {"type": "integer", "minimum": 1, "maximum": 500},
                "slow": {"type": "integer", "minimum": 1, "maximum": 500},
                "signal": {"type": "integer", "minimum": 1, "maximum": 500},
                "deviations": {"type": "number", "exclusiveMinimum": 0, "maximum": 10},
            },
            "required": ["name"],
            "additionalProperties": False,
        }},
        "last": {"type": "integer", "minimum": 1, "maximum": 100, "default": 3, "description": "How many of the latest closed candles to return values for."},
    }, ["symbol", "indicators"])),
    "get_history": (get_history, "Closed deals of the last N days (default 7), optionally for one symbol, with the net trading result.", _schema({
        "days": {"type": "integer", "minimum": 1, "maximum": 365, "default": 7},
        "symbol": SYMBOL_PROP,
    })),
    "list_symbols": (list_symbols, "The broker's symbols whose name contains query, to find the exact name (for example query XAU finds XAUUSD.m).", _schema({
        "query": {"type": "string", "maxLength": 32},
        "limit": {"type": "integer", "minimum": 1, "maximum": 500, "default": 50},
    })),
    "trading_settings": (trading_settings, "The plugin's account-wide settings as the user set them: whether trading and live accounts are allowed, max lots, max orders a day, allowed symbols, required stop loss, max daily loss, max open positions, whether unattended trading is on, whether this is an unattended run, and whether the emergency stop file is present.", _schema()),
    "list_strategies": (list_strategies, "The user's strategy library: each strategy's id, name, executor (claude or robot), status (draft, tested, active, finishing, paused, retired), symbols, timeframe, own limits, version, magic number and open positions and orders. include_text adds the rules. A finishing strategy whose trades are all closed takes its next status here.", _schema({
        "include_text": {"type": "boolean", "default": False, "description": "Add each strategy's rules (text)."},
        "ids": {"type": "array", "items": STRATEGY_ID, "description": "Only these strategies."},
    })),
    "save_strategy": (save_strategy, "Create a strategy (as a draft) or change one: its rules, name, executor, symbols, timeframe or own limits. Changed rules make a new version, and the old one is kept. Only when the user asked for it, in a chat; never in an unattended run.", _schema({
        "id": STRATEGY_ID,
        "text": {"type": "string", "maxLength": 20000, "description": "The rules, in words: entries, exits, stops, sizing, when not to trade."},
        "name": {"type": "string", "maxLength": 60},
        "executor": {"type": "string", "enum": ["claude", "robot"], "description": "Who executes it: claude (checks at each candle close) or robot (an Expert Advisor in MT5; coming later)."},
        "symbols": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 20, "description": "The broker's exact symbol names."},
        "timeframe": {"type": "string", "enum": list(library.TIMEFRAME_MINUTES), "description": "The candles it decides on: it is checked one minute after each of their closes."},
        "limits": {"type": "object", "description": "Its own limits, inside the account-wide ones.", "properties": {
            "max_positions": {"type": "integer", "minimum": 1, "maximum": 100},
            "max_trades_per_day": {"type": "integer", "minimum": 1, "maximum": 500},
            "risk_percent": {"type": "number", "minimum": 0.01, "maximum": 100, "description": "Most of the balance one trade may lose at its stop loss, in %."},
        }, "additionalProperties": False},
    }, ["id"])),
    "set_strategy_status": (set_strategy_status, "Activate, pause or retire a strategy, only when the user asked for it in a chat. One active strategy per symbol. Pausing or retiring an active strategy lets it finish: it opens nothing new and manages its open positions until they are closed (the user can also close them now with close_position).", _schema({
        "id": STRATEGY_ID,
        "status": {"type": "string", "enum": ["active", "paused", "retired"]},
    }, ["id", "status"])),
    "compile_robot": (compile_robot, "Robot strategies: save a new version of the robot's MQL5 code (an Expert Advisor) and compile it with MetaEditor. The code trades ONLY through the Guard's Claude* functions (ClaudeBuy, ClaudeSell, ClaudeClose, ...; see /mt5:robot), which apply the plugin's limits; the plugin adds the limits and the Guard in front of it. Returns errors with line numbers of your code. Only when the user asked, in a chat.", _schema({
        "id": STRATEGY_ID,
        "code": {"type": "string", "maxLength": 200000, "description": "The whole MQL5 source of the robot, with OnInit, OnTick (and OnDeinit). No #include of the Guard or Trade: the plugin adds them."},
    }, ["id", "code"])),
    "backtest_robot": (backtest_robot, "Robot strategies: run the compiled robot in MT5's Strategy Tester (a separate copy of MT5, 30 seconds to a few minutes) and return the results: net profit, profit factor, drawdown, trades, win rate, what the Guard refused. The first backtest of the current robot makes the strategy tested. Only when the user asked, in a chat.", _schema({
        "id": STRATEGY_ID,
        "from": {"type": "string", "description": "First day, like 2026-06-01. Default: 180 days before to."},
        "to": {"type": "string", "description": "Last day. Default: today."},
        "symbol": {"type": "string", "description": "One of the strategy's symbols. Default: its first."},
        "model": {"type": "string", "enum": list(robots.MODELS), "default": "ohlc_m1", "description": "ohlc_m1: fast, good for decisions on closed candles; real_ticks: slowest and most exact; open_prices: fastest, only for robots that act at candle opens."},
        "deposit": {"type": "number", "description": "Starting balance, in the account currency. Default: the account's balance."},
    }, ["id"])),
    "preview_order": (preview_order, "Check an order WITHOUT sending it: the price, margin, loss at the stop loss, profit at the take profit, free margin after, and anything that would block it (the strategy's limits included). Give kind and price for a pending order; leave them out for a market order. Call this before proposing a trade.", _schema(dict(ORDER_PROPS, strategy=STRATEGY_PROP), ["symbol", "side", "volume"])),
    "place_market_order": (place_market_order, "TRADES: open a position at market. The user must have confirmed this exact order. Refused unless the plugin's settings allow it.", _schema(dict(MARKET_PROPS, request_id=REQUEST_ID_PROP, strategy=STRATEGY_PROP), ["symbol", "side", "volume", "request_id"])),
    "place_pending_order": (place_pending_order, "TRADES: place a limit or stop order at a price. The user must have confirmed this exact order. Refused unless the plugin's settings allow it.", _schema(dict(ORDER_PROPS, request_id=REQUEST_ID_PROP, strategy=STRATEGY_PROP), ["symbol", "side", "volume", "kind", "price", "request_id"])),
    "close_position": (close_position, "TRADES: close an open position, in full or in part (volume). The user must have confirmed it.", _schema({
        "ticket": {"type": "integer", "description": "The position's ticket, from list_positions."},
        "volume": VOLUME_PROP,
    }, ["ticket"])),
    "modify_position": (modify_position, "TRADES: set or change a position's stop loss and/or take profit. A field left out stays as it is; null removes it. The user must have confirmed it.", _schema({
        "ticket": {"type": "integer", "description": "The position's ticket, from list_positions."},
        "stop_loss": {"type": ["number", "null"]},
        "take_profit": {"type": ["number", "null"]},
    }, ["ticket"])),
    "cancel_order": (cancel_order, "TRADES: cancel a pending order. The user must have confirmed it.", _schema({
        "ticket": {"type": "integer", "description": "The pending order's ticket, from list_orders."},
    }, ["ticket"])),
}
TRADING_TOOLS = {"place_market_order", "place_pending_order", "close_position", "modify_position", "cancel_order"}
TRADING = {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False, "openWorldHint": True}
LIBRARY_TOOLS = {"save_strategy", "set_strategy_status", "compile_robot", "backtest_robot"}
LIBRARY_WRITE = {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False}


# ---------------------------------------------------------------- protocol

def call_tool(params):
    name = params.get("name")
    args = params.get("arguments") or {}
    if name not in TOOLS or not isinstance(args, dict):
        return {"content": [{"type": "text", "text": f"INVALID_REQUEST: unknown tool {name!r}."}], "isError": True}
    try:
        result = TOOLS[name][0](args)
        return {"content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False, separators=(",", ":"))}]}
    except ToolError as err:
        return {"content": [{"type": "text", "text": f"{err.code}: {err.message}"}], "isError": True}
    except Exception as err:  # never let one bad call stop the server
        traceback.print_exc(file=sys.stderr)
        return {"content": [{"type": "text", "text": f"INTERNAL_ERROR: {type(err).__name__}: {err}"}], "isError": True}


_progress = {"token": None, "count": 0}


def send_progress(text):
    """An MCP progress notification for the tool call running now, when the client asked for them."""
    if _progress["token"] is None:
        return
    _progress["count"] += 1
    note = {"jsonrpc": "2.0", "method": "notifications/progress",
            "params": {"progressToken": _progress["token"], "progress": _progress["count"], "message": text}}
    sys.stdout.write(json.dumps(note, ensure_ascii=False, separators=(",", ":")) + "\n")
    sys.stdout.flush()


def handle(message):
    """The response to one JSON-RPC message, or None for a notification."""
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid request"}}
    if "id" not in message:
        return None  # notifications (initialized, cancelled) need no answer
    msg_id, method, params = message["id"], message.get("method"), message.get("params") or {}
    if method == "initialize":
        asked = params.get("protocolVersion")
        result = {
            "protocolVersion": asked if asked in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0],
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
            "instructions": "Access to the user's MetaTrader 5 terminal. Call terminal_status first, and always say whether the account is demo or LIVE. If a tool says something is not set up or not ready (SETUP_NEEDED, MT5_NOT_CONNECTED, NOT_LOGGED_IN, TRADING_OFF, AUTOTRADING_DISABLED...), tell the user in plain words what is missing and the exact next step the message gives; never ask for their broker password. Never trade without the user's explicit yes to that exact order (use preview_order to show it first), except in an unattended run: trading_settings says autonomous_run true, and then only by the user's active strategies (list_strategies), each order naming its strategy. Change the strategy library (save_strategy, set_strategy_status) only when the user asks.",
        }
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": [
            {"name": name, "description": desc, "inputSchema": schema, "annotations": TRADING if name in TRADING_TOOLS else LIBRARY_WRITE if name in LIBRARY_TOOLS else READ_ONLY}
            for name, (_, desc, schema) in TOOLS.items()
        ]}
    elif method == "tools/call":
        _progress.update(token=(params.get("_meta") or {}).get("progressToken"), count=0)
        try:
            result = call_tool(params)
        finally:
            _progress["token"] = None
    else:
        return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": -32601, "message": f"Method not found: {method}"}}
    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


def main():
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            message = json.loads(line)
        except ValueError:
            reply = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
        else:
            if isinstance(message, list):
                reply = [r for r in map(handle, message) if r is not None] or None
            else:
                reply = handle(message)
        if reply is not None:
            sys.stdout.write(json.dumps(reply, ensure_ascii=False, separators=(",", ":")) + "\n")
            sys.stdout.flush()
    if _lib is not None:
        _lib.shutdown()


if __name__ == "__main__":
    main()
