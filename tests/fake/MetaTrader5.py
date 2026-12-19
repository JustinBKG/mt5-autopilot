"""A stand-in for MetaQuotes' MetaTrader5 package, for tests on Linux.

FAKE_MT5_STATE simulates a situation, comma-separated: no_terminal, logged_out, live,
investor (login cannot trade), algo_off (Algo Trading button off), reject (the broker
rejects orders), no_answer (order_send returns None), market_closed (order_check refuses),
losing (open positions are 600 USD down: equity 9400 on a 10000 balance).
Every order_send request is appended, as JSON, to the file FAKE_MT5_LOG if set.
"""
import datetime
import json
import os
from collections import namedtuple

__version__ = "5.0.fake"
TIMEFRAME_M1, TIMEFRAME_M5, TIMEFRAME_M15, TIMEFRAME_M30 = 1, 5, 15, 30
TIMEFRAME_H1, TIMEFRAME_H4, TIMEFRAME_D1, TIMEFRAME_W1, TIMEFRAME_MN1 = 16385, 16388, 16408, 32769, 49153

STATE = set(filter(None, os.environ.get("FAKE_MT5_STATE", "").split(",")))
NOW = 1764856800  # broker time of the current tick
_initialized = False

Terminal = namedtuple("Terminal", "name company build connected trade_allowed ping_last path data_path commondata_path")
Account = namedtuple("Account", "login name server company trade_mode currency leverage balance equity profit margin margin_free margin_level margin_mode trade_allowed")
Position = namedtuple("Position", "ticket symbol type volume price_open price_current sl tp profit swap time magic comment")
Order = namedtuple("Order", "ticket symbol type volume_current price_open sl tp time_setup time_expiration magic comment")
Deal = namedtuple("Deal", "ticket order position_id time type entry symbol volume price profit commission swap fee comment magic", defaults=(0,))
Symbol = namedtuple("Symbol", "name description path visible spread digits point trade_mode volume_min volume_max volume_step trade_contract_size currency_profit trade_stops_level filling_mode")
Tick = namedtuple("Tick", "time bid ask")
CheckResult = namedtuple("CheckResult", "retcode balance equity profit margin margin_free margin_level comment")
SendResult = namedtuple("SendResult", "retcode deal order volume price bid ask comment request_id")

SYMBOLS = {
    "EURUSD": Symbol("EURUSD", "Euro vs US Dollar", "Forex\\EURUSD", True, 12, 5, 1e-05, 4, 0.01, 100.0, 0.01, 100000.0, "USD", 10, 1),
    "XAUUSD": Symbol("XAUUSD", "Gold vs US Dollar", "Metals\\XAUUSD", False, 25, 2, 0.01, 4, 0.01, 50.0, 0.01, 100.0, "USD", 0, 2),
}
TICKS = {"EURUSD": Tick(NOW, 1.08612, 1.08624), "XAUUSD": Tick(NOW, 2650.10, 2650.35)}

POSITIONS = [
    Position(111, "EURUSD", 0, 0.1, 1.085, 1.08612, 1.082, 1.091, 12.5, 0.0, NOW - 7200, 0, ""),
    Position(112, "XAUUSD", 1, 0.01, 2650.0, 2650.35, 0.0, 0.0, 0.0, -0.4, NOW - 3600, 7, "manual"),
]
if "strategy_trades" in STATE:  # a position and a pending order of the library's first strategy
    POSITIONS.append(Position(113, "EURUSD", 0, 0.02, 1.0855, 1.08612, 1.083, 1.09, 2.4, 0.0, NOW - 1800, 26121001, "s1"))
ORDERS = [Order(201, "EURUSD", 2, 0.1, 1.08, 1.077, 1.09, NOW - 600, 0, 0, "")]
if "strategy_trades" in STATE:
    ORDERS.append(Order(202, "EURUSD", 3, 0.02, 1.0890, 1.0920, 1.0850, NOW - 900, 0, 26121001, "s2"))
HISTORY_ORDERS = []
_next_ticket = [900]


def _log(request):
    path = os.environ.get("FAKE_MT5_LOG")
    if path:
        with open(path, "a") as f:
            f.write(json.dumps(request) + "\n")


def initialize(path=None, **_):
    global _initialized
    _initialized = "no_terminal" not in STATE
    return _initialized


def last_error():
    return (-10003, "IPC initialize failed, MetaTrader 5 x64 not found")


def shutdown():
    pass


def terminal_info():
    folder = os.environ.get("FAKE_MT5_FOLDER", "/nonexistent/MetaTrader 5")
    return Terminal("MetaTrader 5", "Demo Broker Ltd", 4755, True, "algo_off" not in STATE, 42000, folder, folder, os.environ.get("FAKE_MT5_COMMON", "/nonexistent/Common")) if _initialized else None


def account_info():
    if not _initialized or "logged_out" in STATE:
        return None
    mode = 2 if "live" in STATE else 0
    equity = 9400.0 if "losing" in STATE else 10012.5
    return Account(5012345, "Test User", "DemoBroker-Demo", "Demo Broker Ltd", mode, "USD", 100, 10000.0, equity, equity - 10000.0, 220.0, 9792.5, 4551.14, 2, "investor" not in STATE)


def positions_get(symbol=None, ticket=None):
    return tuple(p for p in POSITIONS if symbol in (None, p.symbol) and ticket in (None, p.ticket))


def orders_get(symbol=None, ticket=None):
    return tuple(o for o in ORDERS if symbol in (None, o.symbol) and ticket in (None, o.ticket))


def history_orders_get(start, end):
    return tuple(HISTORY_ORDERS)


def symbol_info(symbol):
    return SYMBOLS.get(symbol)


def symbol_select(symbol, enable=True):
    if symbol in SYMBOLS:
        SYMBOLS[symbol] = SYMBOLS[symbol]._replace(visible=True)
        return True
    return False


def symbol_info_tick(symbol):
    return TICKS.get(symbol)


def series(n):
    """A varying, repeatable price series of n hourly candles, oldest first, ending one hour before NOW."""
    out, close = [], 1.08
    for i in range(n):
        open_ = close
        close = round(1.08 + 0.0005 * ((i * 7) % 11 - 5) + 0.00002 * i, 5)
        out.append({"time": NOW - (n - i) * 3600, "open": open_, "high": round(max(open_, close) + 0.0003, 5),
                    "low": round(min(open_, close) - 0.0003, 5), "close": close, "tick_volume": 100, "spread": 12, "real_volume": 0})
    return out


def copy_rates_from_pos(symbol, timeframe, start, count):
    if "short_history" in STATE:
        count = min(count, 30)
    return series(count)


def copy_rates_range(symbol, timeframe, start, end):
    """Daily candles. FAKE_HISTORY_FROM is the broker's first day (like MT5, a period before it gives
    that first candle), or "unknown": not downloaded, MT5 gives None."""
    first = os.environ.get("FAKE_HISTORY_FROM", "2018-01-01")
    if first == "unknown":
        return None
    begin = max(start, datetime.datetime.fromisoformat(first + "T00:00:00+00:00"))
    return [{"time": int(begin.timestamp())}]


def history_deals_get(start, end):
    return (
        Deal(301, 0, 0, 1764000000, 2, 0, "", 0.0, 0.0, 10000.0, 0.0, 0.0, 0.0, "deposit"),
        # Position 501, opened by the first strategy of a library (magic 26121001), closed through a chat.
        Deal(302, 401, 501, 1764100000, 0, 0, "EURUSD", 0.1, 1.08, 0.0, -0.7, 0.0, 0.0, "", 26121001),
        Deal(303, 402, 501, 1764200000, 1, 1, "EURUSD", 0.1, 1.09, 100.0, -0.7, -1.2, 0.0, "", 26120402),
    )


def symbols_get(group=None):
    if group:
        needle = group.strip("*")
        return tuple(s for s in SYMBOLS.values() if needle in s.name)
    return tuple(SYMBOLS.values())


def order_calc_margin(order_type, symbol, volume, price):
    return round(volume * SYMBOLS[symbol].trade_contract_size * price / 100, 2)


def order_calc_profit(order_type, symbol, volume, price_open, price_close):
    direction = 1 if order_type == 0 else -1
    return round(direction * (price_close - price_open) * volume * SYMBOLS[symbol].trade_contract_size, 2)


def order_check(request):
    if "market_closed" in STATE:
        return CheckResult(10018, 10000.0, 10012.5, 12.5, 220.0, 9792.5, 4551.14, "Market closed")
    return CheckResult(0, 10000.0, 10012.5, 12.5, 320.0, 9692.5, 3128.9, "Done")


def order_send(request):
    _log(request)
    if "no_answer" in STATE:
        return None
    if "reject" in STATE:
        return SendResult(10006, 0, 0, 0.0, 0.0, 0.0, 0.0, "Request rejected", 1)
    _next_ticket[0] += 1
    ticket = _next_ticket[0]
    action = request["action"]
    if action == 1 and "position" not in request:  # open at market
        POSITIONS.append(Position(ticket, request["symbol"], request["type"], request["volume"], request["price"], request["price"], request["sl"], request["tp"], 0.0, 0.0, NOW, request["magic"], request.get("comment", "")))
        HISTORY_ORDERS.append(Order(ticket, request["symbol"], request["type"], 0.0, request["price"], request["sl"], request["tp"], NOW, 0, request["magic"], request.get("comment", "")))
        return SendResult(10009, ticket + 5000, ticket, request["volume"], request["price"], 0.0, 0.0, "Request executed", 1)
    if action == 5:  # pending
        ORDERS.append(Order(ticket, request["symbol"], request["type"], request["volume"], request["price"], request["sl"], request["tp"], NOW, request.get("expiration", 0), request["magic"], request.get("comment", "")))
        return SendResult(10008, 0, ticket, request["volume"], 0.0, 0.0, 0.0, "Request placed", 1)
    return SendResult(10009, ticket + 5000, ticket, request.get("volume", 0.0), request.get("price", 0.0), 0.0, 0.0, "Request executed", 1)
