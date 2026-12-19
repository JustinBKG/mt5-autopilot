"""End-to-end tests: start the server as Claude Code would (one process, MCP on stdin/stdout),
with tests/fake/MetaTrader5.py in place of the real package."""
import datetime
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
SERVER = ROOT / "plugins" / "mt5" / "server" / "mt5_server.py"
FAKE = Path(__file__).resolve().parent / "fake"
LIBRARY = ROOT / "plugins" / "mt5" / "server"
sys.path.insert(0, str(LIBRARY))
if os.name == "nt":  # these tests are the plugin on Linux, where its Windows Python runs in Wine
    os.environ["MT5_LINUX_HOME"] = os.environ["USERPROFILE"]
import library  # noqa: E402
import robots  # noqa: E402

# Every server runs with an empty strategy library unless a test gives one (never the user's own).
EMPTY = tempfile.mkdtemp(prefix="mt5-empty-")


def session(messages, state="", fake=True, settings=None):
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH" and not k.startswith(("MT5_", "FAKE_MT5"))}
    if os.name == "nt":
        env["MT5_LINUX_HOME"] = env["USERPROFILE"]
    env["FAKE_MT5_STATE"] = state
    env["MT5_AUTOTRADE_DIR"] = EMPTY
    env.update(settings or {})
    if fake:
        env["PYTHONPATH"] = str(FAKE)
    text = "".join(json.dumps(m) + "\n" for m in messages)
    out = subprocess.run([sys.executable, str(SERVER)], input=text, capture_output=True, text=True, env=env, timeout=30)
    return [json.loads(line) for line in out.stdout.splitlines() if line.strip()]


READ_TOOLS = {"terminal_status", "get_account", "list_positions", "list_orders", "get_quote", "get_candles", "get_indicators", "get_history", "list_symbols", "trading_settings", "preview_order", "list_strategies"}
LIBRARY_TOOLS = {"save_strategy", "set_strategy_status", "compile_robot", "backtest_robot"}
TRADE_TOOLS = {"place_market_order", "place_pending_order", "close_position", "modify_position", "cancel_order"}

INIT = {"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test", "version": "0"}}}
INITIALIZED = {"jsonrpc": "2.0", "method": "notifications/initialized"}


def _decode(result):
    text = result["content"][0]["text"]
    return (text, True) if result.get("isError") else (json.loads(text), False)


def calls(steps, state="", fake=True, settings=None):
    """Several tool calls in one server process: [(name, args), ...] -> [(data or error text, is_error), ...]."""
    messages = [INIT, INITIALIZED] + [
        {"jsonrpc": "2.0", "id": i + 1, "method": "tools/call", "params": {"name": name, "arguments": args or {}}}
        for i, (name, args) in enumerate(steps)
    ]
    return [_decode(r["result"]) for r in session(messages, state, fake, settings)[1:] if "id" in r]


def call(name, args=None, state="", fake=True, settings=None):
    return calls([(name, args)], state, fake, settings)[0]


class Protocol(unittest.TestCase):
    def test_handshake_and_tool_list(self):
        replies = session([INIT, INITIALIZED, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, {"jsonrpc": "2.0", "id": 2, "method": "ping"}])
        self.assertEqual(len(replies), 3, "a notification gets no reply")
        self.assertEqual(replies[0]["result"]["protocolVersion"], "2025-06-18")
        tools = {t["name"]: t for t in replies[1]["result"]["tools"]}
        self.assertEqual(set(tools), READ_TOOLS | TRADE_TOOLS | LIBRARY_TOOLS)
        for name, tool in tools.items():
            self.assertEqual(tool["annotations"]["readOnlyHint"], name in READ_TOOLS, name)
            self.assertEqual(tool["annotations"]["destructiveHint"], name in TRADE_TOOLS, name)
        self.assertEqual(replies[2]["result"], {})

    def test_unknown_protocol_version_gets_ours(self):
        init = dict(INIT, params=dict(INIT["params"], protocolVersion="1999-01-01"))
        self.assertEqual(session([init])[0]["result"]["protocolVersion"], "2025-06-18")

    def test_bad_input(self):
        replies = session(["not json", {"jsonrpc": "2.0", "id": 5, "method": "nope"}])
        out = subprocess.run([sys.executable, str(SERVER)], input="{oops\n", capture_output=True, text=True, timeout=30)
        self.assertEqual(json.loads(out.stdout)["error"]["code"], -32700)
        self.assertEqual(replies[1]["error"]["code"], -32601)

    def test_unknown_tool(self):
        text, err = call("delete_account")
        self.assertTrue(err)
        self.assertIn("unknown tool", text)


class Tools(unittest.TestCase):
    def test_terminal_status(self):
        data, err = call("terminal_status")
        self.assertFalse(err)
        self.assertFalse(data["trading_settings"]["allow_trading"], "trading is off by default")
        self.assertTrue(data["terminal"]["connected_to_broker"])
        self.assertEqual(data["account"]["environment"], "demo")

    def test_account(self):
        data, _ = call("get_account")
        self.assertEqual(data["environment"], "demo")
        self.assertEqual(data["free_margin"], 9792.5)
        self.assertTrue(data["hedging"])

    def test_positions(self):
        data, _ = call("list_positions")
        self.assertEqual(data["count"], 2)
        self.assertEqual(data["total_profit"], 12.1)
        self.assertEqual(data["positions"][0]["side"], "buy")
        self.assertIsNone(data["positions"][1]["stop_loss"], "0 means no stop loss")
        self.assertEqual(data["positions"][0]["opened"], "2025-12-04 12:00:00")
        only, _ = call("list_positions", {"symbol": "XAUUSD"})
        self.assertEqual(only["count"], 1)

    def test_orders(self):
        data, _ = call("list_orders")
        self.assertEqual(data["orders"][0]["type"], "buy_limit")
        self.assertIsNone(data["orders"][0]["expires"])

    def test_quote_selects_hidden_symbol(self):
        data, err = call("get_quote", {"symbol": "XAUUSD"})
        self.assertFalse(err)
        self.assertEqual(data["trade_mode"], "full")
        text, err = call("get_quote", {"symbol": "NOPE"})
        self.assertTrue(err)
        self.assertTrue(text.startswith("SYMBOL_NOT_FOUND"))

    def test_candles(self):
        data, _ = call("get_candles", {"symbol": "EURUSD", "timeframe": "M15", "count": 3})
        self.assertEqual(data["count"], 3)
        text, err = call("get_candles", {"symbol": "EURUSD", "timeframe": "M2"})
        self.assertTrue(err)
        text, err = call("get_candles", {"symbol": "EURUSD", "count": 5000})
        self.assertTrue(text.startswith("INVALID_REQUEST"))

    def test_history(self):
        data, _ = call("get_history", {"days": 30})
        self.assertEqual(data["count"], 3)
        self.assertEqual(data["net_trading_result"], 97.4)
        self.assertEqual(data["by_strategy"], {"outside the plugin": {"net": 97.4, "closed_trades": 1, "won": 1, "lost": 0}})
        self.assertEqual(data["deals"][0]["type"], "balance")
        data, _ = call("get_history", {"symbol": "EURUSD"})
        self.assertEqual(data["count"], 2)

    def test_symbols(self):
        data, _ = call("list_symbols", {"query": "XAU"})
        self.assertEqual([s["name"] for s in data["symbols"]], ["XAUUSD"])
        text, err = call("list_symbols", {"query": "*,!EUR"})
        self.assertTrue(err, "group syntax is not passed through")

    def test_symbol_argument_is_checked(self):
        text, err = call("get_quote", {"symbol": "EUR USD; rm"})
        self.assertTrue(text.startswith("INVALID_REQUEST"))


sys.path.insert(0, str(FAKE))
import MetaTrader5 as FAKE_LIB  # noqa: E402  the fake, for its price series


def ref_sma(xs, n):
    return [None if i < n - 1 else sum(xs[i - n + 1:i + 1]) / n for i in range(len(xs))]


def ref_ema(xs, n):
    out = []
    for i, x in enumerate(xs):
        if i < n - 1:
            out.append(None)
        elif i == n - 1:
            out.append(sum(xs[:n]) / n)
        else:
            out.append(out[-1] + (2 / (n + 1)) * (x - out[-1]))
    return out


def ref_rsi(xs, n):
    out = [None] * len(xs)
    up = dn = 0.0
    for i in range(1, len(xs)):
        change = xs[i] - xs[i - 1]
        g, l = max(change, 0), max(-change, 0)
        if i <= n:
            up += g / n
            dn += l / n
        else:
            up = (up * (n - 1) + g) / n
            dn = (dn * (n - 1) + l) / n
        if i >= n:
            out[i] = 100 - 100 / (1 + up / dn) if dn else 100.0
    return out


class Indicators(unittest.TestCase):
    """get_indicators against separately written reference calculations, on the fake's price series."""

    def candles(self, args):
        data, err = call("get_indicators", dict({"symbol": "EURUSD", "timeframe": "H1", "last": 5}, **args))
        self.assertFalse(err, data)
        return data

    def test_values_match_references(self):
        data = self.candles({"indicators": [{"name": "sma", "period": 20}, {"name": "ema", "period": 50}, {"name": "rsi"}, {"name": "atr"},
                                            {"name": "highest", "period": 10}, {"name": "lowest", "period": 10}]})
        self.assertEqual(len(data["closed_candles"]), 5)
        count = 5 + 50 * 5 + 50  # last + longest period * warm-up + margin, as the server asks
        s = FAKE_LIB.series(count)
        closes = [c["close"] for c in s]
        self.assertEqual([c["close"] for c in data["closed_candles"]], closes[-5:], "the last closed candles, oldest first")
        ind = data["indicators"]
        for key, ref, places in (("sma_20", ref_sma(closes, 20), 5), ("ema_50", ref_ema(closes, 50), 5), ("rsi_14", ref_rsi(closes, 14), 2)):
            for got, want in zip(ind[key], ref[-5:]):
                self.assertAlmostEqual(got, want, places=places, msg=key)
        tr = [s[0]["high"] - s[0]["low"]] + [max(s[i]["high"], s[i - 1]["close"]) - min(s[i]["low"], s[i - 1]["close"]) for i in range(1, len(s))]
        for got, want in zip(ind["atr_14"], ref_sma(tr, 14)[-5:]):
            self.assertAlmostEqual(got, want, places=5, msg="atr is a simple average of the true range, as in MT5")
        self.assertEqual(ind["highest_10"][-1], max(c["high"] for c in s[-10:]))
        self.assertEqual(ind["lowest_10"][-1], min(c["low"] for c in s[-10:]))

    def test_macd_and_bollinger(self):
        data = self.candles({"indicators": [{"name": "macd"}, {"name": "bollinger", "period": 20, "deviations": 2}]})
        s = FAKE_LIB.series(5 + 35 * 5 + 50)
        closes = [c["close"] for c in s]
        main = [None if a is None or b is None else a - b for a, b in zip(ref_ema(closes, 12), ref_ema(closes, 26))]
        start = 25
        signal = [None] * start + ref_sma(main[start:], 9)
        macd = data["indicators"]["macd_12_26_9"]
        for got, want in zip(macd["main"], main[-5:]):
            self.assertAlmostEqual(got, want, places=7)
        for got, want in zip(macd["signal"], signal[-5:]):
            self.assertAlmostEqual(got, want, places=7, msg="MT5's MACD signal is a simple average")
        bands = data["indicators"]["bollinger_20_2"]
        mid = sum(closes[-20:]) / 20
        sd = (sum((x - mid) ** 2 for x in closes[-20:]) / 20) ** 0.5
        self.assertAlmostEqual(bands["middle"][-1], mid, places=5)
        self.assertAlmostEqual(bands["upper"][-1], mid + 2 * sd, places=5)

    def test_forming_candle_left_out_and_errors(self):
        data = self.candles({"indicators": [{"name": "sma", "period": 5}]})
        self.assertIn("CLOSED", data["note"])
        for bad in ([], [{"name": "magic"}], [{"name": "macd", "fast": 30, "slow": 10}], [{"name": "sma", "period": 0}], "ema"):
            text, err = call("get_indicators", {"symbol": "EURUSD", "indicators": bad})
            self.assertTrue(err and text.startswith("INVALID_REQUEST"), (bad, text))

    def test_short_history_is_flagged(self):
        data, err = call("get_indicators", {"symbol": "EURUSD", "indicators": [{"name": "ema", "period": 20}]}, state="short_history")
        self.assertFalse(err, data)
        self.assertIn("Only 30 closed candles", data["note"])


class Failures(unittest.TestCase):
    def test_no_terminal(self):
        text, err = call("get_account", state="no_terminal")
        self.assertTrue(err)
        self.assertTrue(text.startswith("MT5_NOT_CONNECTED"))

    def test_logged_out(self):
        text, err = call("list_positions", state="logged_out")
        self.assertTrue(text.startswith("NOT_LOGGED_IN"))

    def test_library_missing(self):
        text, err = call("terminal_status", fake=False)
        self.assertTrue(text.startswith("MT5_LIBRARY_MISSING"))


class NotReadyYet(unittest.TestCase):
    """A user asks before the setup is finished: every answer names what is missing and the next step."""

    def test_setup_needed_mode(self):
        env = {"MT5_SETUP_PROBLEM": "Wine is not installed."}
        text, err = call("terminal_status", settings=env)
        self.assertTrue(text.startswith("SETUP_NEEDED"), text)
        self.assertIn("mt5 install", text)
        self.assertIn("/mt5:setup", text)
        text, err = call("place_market_order", BUY, settings=dict(env, MT5_ALLOW_TRADING="true"))
        self.assertTrue(text.startswith("SETUP_NEEDED"), text)
        data, err = call("trading_settings", settings=env)
        self.assertFalse(err, "settings are readable even before MT5 is installed")

    @unittest.skipIf(os.name == "nt", "Linux script")
    def test_run_server_falls_back_when_mt5_is_missing(self):
        env = {k: v for k, v in os.environ.items() if not k.startswith("MT5_")}
        env["MT5_WINEPREFIX"] = "/nonexistent/prefix"
        text = json.dumps(INIT) + "\n" + json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "get_account", "arguments": {}}}) + "\n"
        out = subprocess.run([str(ROOT / "plugins/mt5/scripts/run-server")], input=text, capture_output=True, text=True, env=env, timeout=60)
        replies = [json.loads(line) for line in out.stdout.splitlines() if line.strip()]
        self.assertEqual(len(replies), 2, out.stderr)
        answer = replies[1]["result"]["content"][0]["text"]
        self.assertTrue(answer.startswith("SETUP_NEEDED"), answer)
        self.assertIn("MT5 is not installed" if shutil.which("wine") else "Wine is not installed", answer)

    def test_messages_give_the_mt5_command(self):
        self.assertIn("mt5 start", call("get_account", state="no_terminal")[0])
        self.assertIn("mt5 login", call("list_positions", state="logged_out")[0])
        self.assertIn("mt5 install", call("terminal_status", fake=False)[0])
        text, _ = calls([("place_market_order", BUY)], state="algo_off", settings={"MT5_ALLOW_TRADING": "true"})[0]
        self.assertIn("Algo Trading button", text)
        text, _ = call("place_market_order", BUY)
        self.assertIn("/plugin", text)


ON = {"MT5_ALLOW_TRADING": "true"}
BUY = {"symbol": "EURUSD", "side": "buy", "volume": 0.05, "stop_loss": 1.083, "take_profit": 1.092, "request_id": "test-0001"}


class Trading(unittest.TestCase):
    def setUp(self):
        fd, self.log = tempfile.mkstemp(suffix=".jsonl")
        os.close(fd)

    def tearDown(self):
        os.unlink(self.log)

    def run_calls(self, steps, state="", settings=None):
        env = dict(ON if settings is None else settings, FAKE_MT5_LOG=self.log)
        return calls(steps, state=state, settings=env)

    def sent(self):
        return [json.loads(line) for line in Path(self.log).read_text().splitlines()]

    def refused(self, result, code):
        text, err = result
        self.assertTrue(err, f"expected {code}, got {text}")
        self.assertTrue(text.startswith(code), text)
        self.assertEqual(self.sent(), [], "nothing may be sent")

    # the gate
    def test_trading_is_off_by_default(self):
        self.refused(self.run_calls([("place_market_order", BUY)], settings={})[0], "TRADING_OFF")
        for value in ("", "false", "${user_config.allow_trading}"):
            self.refused(self.run_calls([("close_position", {"ticket": 111})], settings={"MT5_ALLOW_TRADING": value})[0], "TRADING_OFF")

    def test_live_refused_unless_allowed(self):
        self.refused(self.run_calls([("place_market_order", BUY)], state="live")[0], "LIVE_REFUSED")
        self.refused(self.run_calls([("close_position", {"ticket": 111})], state="live")[0], "LIVE_REFUSED")
        data, err = self.run_calls([("place_market_order", BUY)], state="live", settings=dict(ON, MT5_ALLOW_LIVE="true"))[0]
        self.assertFalse(err, data)
        self.assertEqual(data["account"]["environment"], "live")

    def test_investor_login_and_algo_off(self):
        self.refused(self.run_calls([("place_market_order", BUY)], state="investor")[0], "ACCOUNT_READ_ONLY")
        self.refused(self.run_calls([("place_market_order", BUY)], state="algo_off")[0], "AUTOTRADING_DISABLED")

    # opening orders
    def test_market_order(self):
        data, err = self.run_calls([("place_market_order", BUY)])[0]
        self.assertFalse(err, data)
        self.assertEqual(data["result"]["status"], "done")
        self.assertEqual(data["order"]["loss_at_stop_loss"], -16.2)
        [request] = self.sent()
        self.assertEqual(request["action"], 1)
        self.assertEqual(request["type"], 0)
        self.assertEqual(request["price"], 1.08624, "a buy fills at the ask")
        self.assertEqual(request["sl"], 1.083)
        self.assertEqual(request["comment"], "cl:test-0001")
        self.assertEqual(request["magic"], 26120401)
        self.assertEqual(request["type_filling"], 0, "EURUSD allows fill-or-kill")

    def test_same_request_id_is_never_sent_twice(self):
        first, second = self.run_calls([("place_market_order", BUY), ("place_market_order", BUY)])
        self.assertFalse(first[1])
        self.assertTrue(second[0]["already_sent"])
        self.assertEqual(len(self.sent()), 1)

    def test_request_id_required(self):
        self.refused(self.run_calls([("place_market_order", dict(BUY, request_id=None))])[0], "INVALID_REQUEST")
        self.refused(self.run_calls([("place_market_order", dict(BUY, request_id="x"))])[0], "INVALID_REQUEST")

    def test_volume_limits(self):
        self.refused(self.run_calls([("place_market_order", dict(BUY, volume=0.5))])[0], "VOLUME_LIMIT")
        self.refused(self.run_calls([("place_market_order", dict(BUY, volume="0.015"))])[0], "INVALID_VOLUME")
        self.refused(self.run_calls([("place_market_order", dict(BUY, volume=0))])[0], "INVALID_REQUEST")
        self.refused(self.run_calls([("place_market_order", dict(BUY, volume=True))])[0], "INVALID_REQUEST")
        data, err = self.run_calls([("place_market_order", dict(BUY, volume=0.5))], settings=dict(ON, MT5_MAX_VOLUME="1"))[0]
        self.assertFalse(err, data)
        data, err = self.run_calls([("place_market_order", dict(BUY, volume=0.5))], settings=dict(ON, MT5_MAX_VOLUME="${user_config.max_volume}"))[0]
        self.assertTrue(data.startswith("VOLUME_LIMIT"), "an unfilled setting falls back to the cautious default")

    def test_stop_loss_rules(self):
        no_sl = {k: v for k, v in BUY.items() if k != "stop_loss"}
        self.refused(self.run_calls([("place_market_order", no_sl)])[0], "STOP_LOSS_REQUIRED")
        self.refused(self.run_calls([("place_market_order", dict(BUY, stop_loss=1.09))])[0], "INVALID_STOPS")
        self.refused(self.run_calls([("place_market_order", dict(BUY, take_profit=1.08))])[0], "INVALID_STOPS")
        self.refused(self.run_calls([("place_market_order", dict(BUY, stop_loss=1.0862))])[0], "INVALID_STOPS")
        sell = dict(BUY, side="sell", stop_loss=1.0880, take_profit=1.0800)
        self.assertFalse(self.run_calls([("place_market_order", sell)])[0][1])
        data, err = self.run_calls([("place_market_order", no_sl)], settings=dict(ON, MT5_REQUIRE_STOP_LOSS="false"))[0]
        self.assertFalse(err, data)

    def test_allowed_symbols(self):
        gold = dict(BUY, symbol="XAUUSD", volume=0.01, stop_loss=2640, take_profit=2670)
        self.refused(self.run_calls([("place_market_order", gold)], settings=dict(ON, MT5_ALLOWED_SYMBOLS="EURUSD, GBPUSD"))[0], "SYMBOL_NOT_ALLOWED")
        self.assertFalse(self.run_calls([("place_market_order", gold)])[0][1])

    def test_daily_limit(self):
        steps = [("place_market_order", dict(BUY, request_id=f"order-000{i}")) for i in range(3)]
        results = self.run_calls(steps, settings=dict(ON, MT5_MAX_ORDERS_PER_DAY="2"))
        self.assertFalse(results[0][1])
        self.assertFalse(results[1][1])
        self.assertTrue(results[2][0].startswith("DAILY_LIMIT"))
        self.assertEqual(len(self.sent()), 2)

    def test_pending_order(self):
        limit = dict(BUY, kind="limit", price=1.0840, stop_loss=1.0810, take_profit=1.0900, expires_in_hours=24)
        self.refused(self.run_calls([("place_pending_order", dict(limit, price=1.0870))])[0], "INVALID_PRICE")
        data, err = self.run_calls([("place_pending_order", limit)])[0]
        self.assertFalse(err, data)
        self.assertEqual(data["result"]["status"], "placed")
        [request] = self.sent()
        self.assertEqual((request["action"], request["type"], request["type_filling"], request["type_time"]), (5, 2, 2, 2))
        self.assertEqual(request["expiration"], 1764856800 + 24 * 3600)
        stop = dict(BUY, side="sell", kind="stop", price=1.0840, stop_loss=1.0870, take_profit=1.0800, request_id="test-0002")
        self.assertFalse(self.run_calls([("place_pending_order", stop)])[0][1])

    # managing
    def test_close_position(self):
        self.refused(self.run_calls([("close_position", {"ticket": 999})])[0], "POSITION_NOT_FOUND")
        self.refused(self.run_calls([("close_position", {"ticket": 111, "volume": 0.2})])[0], "INVALID_VOLUME")
        data, err = self.run_calls([("close_position", {"ticket": 111, "volume": 0.05})])[0]
        self.assertFalse(err, data)
        [request] = self.sent()
        self.assertEqual((request["type"], request["position"], request["price"], request["magic"]), (1, 111, 1.08612, 26120402))

    def test_closing_ignores_size_and_daily_limits(self):
        data, err = self.run_calls([("close_position", {"ticket": 111})], settings=dict(ON, MT5_MAX_VOLUME="0.01", MT5_MAX_ORDERS_PER_DAY="1"))[0]
        self.assertFalse(err, data)

    def test_modify_position(self):
        self.refused(self.run_calls([("modify_position", {"ticket": 111, "stop_loss": None})])[0], "STOP_LOSS_REQUIRED")
        self.refused(self.run_calls([("modify_position", {"ticket": 111, "stop_loss": 1.087})])[0], "INVALID_STOPS")
        self.refused(self.run_calls([("modify_position", {"ticket": 111})])[0], "INVALID_REQUEST")
        data, err = self.run_calls([("modify_position", {"ticket": 111, "stop_loss": 1.0845})])[0]
        self.assertFalse(err, data)
        self.assertEqual(data["stop_loss"], {"was": 1.082, "now": 1.0845})
        self.assertEqual(data["take_profit"]["now"], 1.091, "a field left out is kept")
        [request] = self.sent()
        self.assertEqual((request["action"], request["sl"], request["tp"]), (6, 1.0845, 1.091))

    def test_cancel_order(self):
        self.refused(self.run_calls([("cancel_order", {"ticket": 5})])[0], "ORDER_NOT_FOUND")
        data, err = self.run_calls([("cancel_order", {"ticket": 201})])[0]
        self.assertFalse(err, data)
        self.assertEqual(self.sent(), [{"action": 8, "order": 201, "magic": 26120402}])

    # preview and broker answers
    def test_preview_sends_nothing(self):
        args = {k: v for k, v in BUY.items() if k != "request_id"}
        data, err = self.run_calls([("preview_order", args)], settings={})[0]
        self.assertFalse(err, data)
        self.assertFalse(data["sent"])
        self.assertFalse(data["can_send"])
        self.assertIn("allow_trading is off in the plugin's settings", data["blockers"])
        self.assertEqual(data["order"]["profit_at_take_profit"], 28.8)
        self.assertEqual(data["free_margin_after"], 9692.5)
        data, _ = self.run_calls([("preview_order", args)])[0]
        self.assertTrue(data["can_send"])
        self.assertEqual(self.sent(), [])

    def test_broker_refusals(self):
        self.refused(self.run_calls([("place_market_order", BUY)], state="market_closed")[0], "MARKET_CLOSED")
        text, err = self.run_calls([("place_market_order", BUY)], state="reject")[0]
        self.assertTrue(text.startswith("ORDER_REJECTED"))
        text, err = self.run_calls([("place_market_order", BUY)], state="no_answer")[0]
        self.assertTrue(text.startswith("OUTCOME_UNKNOWN"))
        self.assertIn("list_positions", text)


class Autonomy(unittest.TestCase):
    """Limits on opening new orders, and the settings of unattended trading."""

    def setUp(self):
        fd, self.log = tempfile.mkstemp(suffix=".jsonl")
        os.close(fd)

    def tearDown(self):
        os.unlink(self.log)

    def run_calls(self, steps, state="", **settings):
        return calls(steps, state=state, settings=dict(ON, FAKE_MT5_LOG=self.log, **settings))

    def sent(self):
        return [json.loads(line) for line in Path(self.log).read_text().splitlines()]

    def test_daily_loss_limit(self):
        text, err = self.run_calls([("place_market_order", BUY)], state="losing")[0]
        self.assertTrue(text.startswith("DAILY_LOSS_LIMIT"), text)
        self.assertIn("-600.00 USD", text)
        self.assertEqual(self.sent(), [])
        data, err = self.run_calls([("place_market_order", BUY)], state="losing", MT5_MAX_DAILY_LOSS_PERCENT="10")[0]
        self.assertFalse(err, data)

    def test_closing_is_allowed_past_the_loss_limit(self):
        data, err = self.run_calls([("close_position", {"ticket": 111})], state="losing")[0]
        self.assertFalse(err, data)

    def test_open_positions_limit(self):
        text, err = self.run_calls([("place_market_order", BUY)], MT5_MAX_OPEN_POSITIONS="2")[0]
        self.assertTrue(text.startswith("POSITION_LIMIT"), text)
        self.assertEqual(self.sent(), [])

    def test_stop_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            stop = os.path.join(tmp, "STOP")
            self.assertFalse(self.run_calls([("place_market_order", BUY)], MT5_STOP_FILE=stop)[0][1], "no file, no stop")
            Path(stop).touch()
            text, err = self.run_calls([("place_market_order", dict(BUY, request_id="test-0002"))], MT5_STOP_FILE=stop)[0]
            self.assertTrue(text.startswith("STOPPED"), text)
            self.assertFalse(self.run_calls([("modify_position", {"ticket": 111, "stop_loss": 1.0845})], MT5_STOP_FILE=stop)[0][1])

    def test_preview_lists_the_new_blockers(self):
        args = {k: v for k, v in BUY.items() if k != "request_id"}
        data, _ = self.run_calls([("preview_order", args)], state="losing", MT5_MAX_OPEN_POSITIONS="2")[0]
        self.assertFalse(data["can_send"])
        self.assertTrue(any("max_open_positions" in b for b in data["blockers"]))
        self.assertTrue(any("max_daily_loss_percent" in b for b in data["blockers"]))

    def test_unattended_run_needs_the_setting_and_the_runner(self):
        run = {"MT5_AUTONOMOUS_RUN": "1"}
        cases = [({}, False), (run, False), ({"MT5_UNATTENDED_TRADING": "true"}, False),
                 (dict(run, MT5_UNATTENDED_TRADING="true"), True), (dict(run, MT5_UNATTENDED_TRADING="false"), False),
                 (dict(run, MT5_UNATTENDED_TRADING="${user_config.unattended_trading}"), False)]
        for env, expected in cases:
            data, _ = call("trading_settings", settings=env)
            self.assertEqual(data["autonomous_run"], expected, env)

    def test_new_settings_defaults(self):
        data, _ = call("trading_settings")
        self.assertEqual((data["max_daily_loss_percent"], data["max_open_positions"]), ("5", 5))
        self.assertFalse(data["unattended_trading"])
        self.assertNotIn("strategy_text", data)


class Library(unittest.TestCase):
    """server/library.py on its own: statuses, versions, one active strategy per symbol, finishing."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def new(self, sid, symbols=("EURUSD",), timeframe="H1", executor="claude"):
        return library.save(self.base, sid, text=f"Rules of {sid}", symbols=list(symbols), timeframe=timeframe, executor=executor)[0]

    def test_save_draft_versions_and_magic(self):
        a = self.new("trend-eur")
        b = self.new("breakout-gold", ["XAUUSD"])
        self.assertEqual((a["status"], a["version"], a["magic"], b["magic"]), ("draft", 1, 26121001, 26121002))
        meta, changed = library.save(self.base, "trend-eur", text="Better rules")
        self.assertEqual((meta["version"], changed), (2, ["rules"]))
        self.assertEqual(library.save(self.base, "trend-eur", text="Better rules")[1], [], "same text, no new version")
        folder = Path(self.base, "strategies", "trend-eur")
        self.assertEqual(sorted(p.name for p in (folder / "versions").iterdir()), ["v1.md", "v2.md"])
        self.assertEqual((folder / "versions" / "v1.md").read_text(), "Rules of trend-eur\n")
        self.assertEqual(library.get(self.base, "trend-eur", with_text=True)["text"], "Better rules\n")

    def test_bad_input(self):
        for kwargs in ({"text": "x", "symbols": "EURUSD"}, {"text": "x", "timeframe": "H2"}, {"text": "x", "executor": "me"},
                       {"text": "x", "limits": {"max_positions": 0}}, {"text": "x", "limits": {"leverage": 5}}, {}):
            with self.assertRaises(library.LibraryError, msg=kwargs):
                library.save(self.base, "s1", **kwargs)
        with self.assertRaises(library.LibraryError):
            library.save(self.base, "Bad Id", text="x")
        with self.assertRaises(library.LibraryError) as err:
            library.get(self.base, "nope")
        self.assertEqual(err.exception.code, "STRATEGY_NOT_FOUND")

    def test_one_active_strategy_per_symbol(self):
        self.new("trend-eur", ["EURUSD", "GBPUSD"])
        self.new("breakout-eur", ["EURUSD"])
        self.new("gold", ["XAUUSD"])
        library.set_status(self.base, "trend-eur", "active")
        library.set_status(self.base, "gold", "active")  # other symbols: fine at the same time
        with self.assertRaises(library.LibraryError) as err:
            library.set_status(self.base, "breakout-eur", "active")
        self.assertEqual(err.exception.code, "SYMBOL_TAKEN")
        self.assertIn("trend-eur", err.exception.message)
        with self.assertRaises(library.LibraryError):
            library.save(self.base, "gold", symbols=["XAUUSD", "GBPUSD"])  # an active one cannot take a taken symbol

    def test_switch_lets_the_old_one_finish(self):
        a = self.new("trend-eur")
        self.new("breakout-eur")
        library.set_status(self.base, "trend-eur", "active")
        meta, note = library.set_status(self.base, "trend-eur", "paused")
        self.assertEqual((meta["status"], meta["then"]), ("finishing", "paused"))
        self.assertIn("opens nothing new", note)
        library.set_status(self.base, "breakout-eur", "active")  # the symbol is free for a new active one
        open_trades = {("EURUSD", a["magic"]): 1}
        self.assertEqual(library.symbol_busy(self.base, "breakout-eur", "EURUSD", open_trades), "trend-eur")
        self.assertEqual(library.settle(self.base, {a["magic"]: 1}), [], "still has a trade")
        self.assertEqual(library.settle(self.base, {}), ["trend-eur"])
        self.assertEqual(library.get(self.base, "trend-eur")["status"], "paused")
        self.assertIsNone(library.symbol_busy(self.base, "breakout-eur", "EURUSD", open_trades))

    def test_statuses(self):
        self.new("s1")
        self.assertEqual(library.set_status(self.base, "s1", "retired")[0]["status"], "retired", "not active: at once")
        self.new("robot-1", executor="robot")
        with self.assertRaises(library.LibraryError) as err:
            library.set_status(self.base, "robot-1", "active")
        self.assertEqual(err.exception.code, "ROBOT_NOT_TESTED")
        with self.assertRaises(library.LibraryError):
            library.set_status(self.base, "s1", "finishing")
        library.set_status(self.base, "s1", "active")
        with self.assertRaises(library.LibraryError) as err:
            library.save(self.base, "s1", executor="robot")
        self.assertEqual(err.exception.code, "STRATEGY_ACTIVE")

    def test_next_check(self):
        self.assertEqual(library.next_check(self.base, 1000), (None, []))
        self.new("h1", ["EURUSD"], "H1")
        self.new("h4", ["XAUUSD"], "H4")
        self.new("m15", ["GBPUSD"], "M15")
        library.set_status(self.base, "h1", "active")
        library.set_status(self.base, "h4", "active")
        t = 1764864000  # a whole day (00:00 UTC)
        self.assertEqual(library.next_check(self.base, t + 120), (t + 3600 + 60, ["h1"]))
        self.assertEqual(library.next_check(self.base, t + 3 * 3600 + 120), (t + 4 * 3600 + 60, ["h1", "h4"]))
        self.assertEqual(library.next_check(self.base, t + 30), (t + 60, ["h1", "h4"]), "just before the check")
        # a broker on UTC+2: its H4 candles close at 02:00, 06:00... UTC
        self.assertEqual(library.next_check(self.base, t + 120 + 3600, offset=7200), (t + 2 * 3600 + 60, ["h1", "h4"]))
        library.set_status(self.base, "m15", "active")
        self.assertEqual(library.next_check(self.base, t + 120), (t + 900 + 60, ["m15"]))
        library.set_status(self.base, "h1", "paused")  # finishing still gets checks, to manage its trades
        self.assertIn("h1", library.next_check(self.base, t + 3000)[1])


class Strategies(unittest.TestCase):
    """The server with a strategy library: labels, rules per strategy, finishing, unattended runs."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = self.tmp.name
        fd, self.log = tempfile.mkstemp(suffix=".jsonl")
        os.close(fd)
        library.save(self.base, "trend-eur", text="Buy EURUSD on a close above the 50 EMA.", symbols=["EURUSD"], limits={"max_positions": 1})
        library.save(self.base, "gold", text="Sell gold.", symbols=["XAUUSD"])
        library.save(self.base, "breakout-eur", text="Breakouts.", symbols=["EURUSD"])

    def tearDown(self):
        self.tmp.cleanup()
        os.unlink(self.log)

    def run_calls(self, steps, state="", **settings):
        return calls(steps, state=state, settings=dict(ON, FAKE_MT5_LOG=self.log, MT5_AUTOTRADE_DIR=self.base, **settings))

    def sent(self):
        return [json.loads(line) for line in Path(self.log).read_text().splitlines()]

    def activate(self, sid):
        library.set_status(self.base, sid, "active")

    def test_orders_carry_their_strategy(self):
        self.activate("trend-eur")
        data, err = self.run_calls([("place_market_order", dict(BUY, strategy="trend-eur"))])[0]
        self.assertFalse(err, data)
        self.assertEqual(data["strategy"], "trend-eur")
        self.assertEqual(self.sent()[0]["magic"], 26121001)
        data, _ = self.run_calls([("place_market_order", BUY)])[0]
        self.assertEqual(self.sent()[1]["magic"], 26120401, "by hand in a chat: no strategy")

    def test_strategy_rules(self):
        cases = [("draft", dict(BUY, strategy="trend-eur"), "STRATEGY_NOT_ACTIVE"),
                 ("nope", dict(BUY, strategy="no-such"), "STRATEGY_NOT_FOUND")]
        for _, args, code in cases:
            text, err = self.run_calls([("place_market_order", args)])[0]
            self.assertTrue(text.startswith(code), text)
        self.activate("gold")
        text, _ = self.run_calls([("place_market_order", dict(BUY, strategy="gold"))])[0]
        self.assertTrue(text.startswith("SYMBOL_NOT_IN_STRATEGY"), text)
        self.activate("trend-eur")
        text, _ = self.run_calls([("place_market_order", dict(BUY, strategy="trend-eur"))], state="strategy_trades")[0]
        self.assertTrue(text.startswith("STRATEGY_POSITION_LIMIT"), text)
        library.save(self.base, "trend-eur", limits={"risk_percent": 0.1})
        text, _ = self.run_calls([("place_market_order", dict(BUY, strategy="trend-eur"))])[0]
        self.assertTrue(text.startswith("STRATEGY_RISK_LIMIT"), text)  # 0.05 lot to 1.083 loses 16.20 USD, over 10 USD
        self.assertEqual(self.sent(), [])
        data, _ = self.run_calls([("preview_order", {k: v for k, v in BUY.items() if k != "request_id"} | {"strategy": "trend-eur"})])[0]
        self.assertFalse(data["can_send"])
        self.assertTrue(any("risk_percent" in b for b in data["blockers"]), data["blockers"])

    def test_switch_waits_for_the_finishing_strategy(self):
        self.activate("trend-eur")
        data, _ = self.run_calls([("set_strategy_status", {"id": "trend-eur", "status": "paused"})], state="strategy_trades")[0]
        self.assertEqual(data["strategy"]["status"], "finishing")
        self.assertEqual((data["its_open_positions"], data["its_pending_orders"]), ([113], [202]))
        self.assertFalse(self.run_calls([("set_strategy_status", {"id": "breakout-eur", "status": "active"})])[0][1])
        text, _ = self.run_calls([("place_market_order", dict(BUY, strategy="breakout-eur"))], state="strategy_trades")[0]
        self.assertTrue(text.startswith("SYMBOL_BUSY"), text)
        self.assertIn("trend-eur", text)
        text, _ = self.run_calls([("place_market_order", dict(BUY, strategy="trend-eur"))], state="strategy_trades")[0]
        self.assertTrue(text.startswith("STRATEGY_NOT_ACTIVE"), text)
        self.assertIn("finish", text)
        # its trades closed: list_strategies sees it and the strategy becomes paused
        data, _ = self.run_calls([("list_strategies", {})])[0]
        self.assertEqual(data["finished_now"], ["trend-eur"])
        self.assertEqual({m["id"]: m["status"] for m in data["strategies"]}["trend-eur"], "paused")
        self.assertFalse(self.run_calls([("place_market_order", dict(BUY, strategy="breakout-eur"))])[0][1])

    def test_pause_without_trades_is_at_once(self):
        self.activate("trend-eur")
        data, _ = self.run_calls([("set_strategy_status", {"id": "trend-eur", "status": "retired"})])[0]
        self.assertEqual(data["strategy"]["status"], "retired")

    def test_listing_shows_owners_and_results(self):
        self.activate("trend-eur")
        (positions, _), (orders, _), (history, _), (lib, _) = self.run_calls(
            [("list_positions", {}), ("list_orders", {}), ("get_history", {"days": 30}), ("list_strategies", {"include_text": True})], state="strategy_trades")
        self.assertEqual([p["strategy"] for p in positions["positions"]], ["outside the plugin", "outside the plugin", "trend-eur"])
        self.assertEqual([o["strategy"] for o in orders["orders"]], ["outside the plugin", "trend-eur"])
        self.assertEqual(history["by_strategy"], {"trend-eur": {"net": 97.4, "closed_trades": 1, "won": 1, "lost": 0}})
        mine = {m["id"]: m for m in lib["strategies"]}["trend-eur"]
        self.assertEqual((mine["open_positions"], mine["open_orders"]), (1, 1))
        self.assertIn("50 EMA", mine["text"])

    def test_save_through_the_server(self):
        data, err = self.run_calls([("save_strategy", {"id": "new-one", "text": "Rules", "symbols": ["GBPUSD"], "timeframe": "M15", "limits": {"risk_percent": 0.5}})])[0]
        self.assertFalse(err, data)
        self.assertEqual((data["strategy"]["status"], data["strategy"]["timeframe"]), ("draft", "M15"))
        self.assertIn("activated", data["note"])
        text, err = self.run_calls([("save_strategy", {"id": "x"})])[0]
        self.assertTrue(text.startswith("INVALID_REQUEST"), text)

    def test_unattended_run(self):
        run = {"MT5_UNATTENDED_TRADING": "true", "MT5_AUTONOMOUS_RUN": "1"}
        self.activate("trend-eur")
        text, _ = self.run_calls([("place_market_order", BUY)], **run)[0]
        self.assertTrue(text.startswith("STRATEGY_REQUIRED"), text)
        for step in [("close_position", {"ticket": 111}), ("modify_position", {"ticket": 111, "stop_loss": 1.0845}), ("cancel_order", {"ticket": 201})]:
            text, _ = self.run_calls([step], state="strategy_trades", **run)[0]
            self.assertTrue(text.startswith("NOT_YOURS"), text)
        self.assertEqual(self.sent(), [])
        self.assertFalse(self.run_calls([("close_position", {"ticket": 113})], state="strategy_trades", **run)[0][1], "its own: allowed")
        for step in [("save_strategy", {"id": "gold", "text": "Buy gold."}), ("set_strategy_status", {"id": "gold", "status": "active"})]:
            text, _ = self.run_calls([step], **run)[0]
            self.assertTrue(text.startswith("NOT_IN_UNATTENDED_RUN"), text)
        # with someone here, the user's own positions can be managed
        self.assertFalse(self.run_calls([("close_position", {"ticket": 111})])[0][1])


ROBOT = """// EMA cross robot (test)
input double Lots = 0.01;
int OnInit() { return INIT_SUCCEEDED; }
void OnTick()
  {
   if(!ClaudeNewBar(_Symbol, CLAUDE_TIMEFRAME)) return;   // OrderSend in a comment is fine
   ClaudeBuy(_Symbol, Lots, SymbolInfoDouble(_Symbol, SYMBOL_ASK) - 0.002);
  }
"""


class Robots(unittest.TestCase):
    """compile_robot and backtest_robot, with tests/fake/mt5_exec.py in place of MetaEditor and the tester."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.base = str(root / "lib")
        self.main = root / "MetaTrader 5"
        self.tester = root / "MetaTrader 5 Tester"
        self.common = root / "Common"
        (self.main / "Config").mkdir(parents=True)
        (self.main / "Config" / "accounts.dat").write_text("x")
        self.tester.mkdir()
        (self.tester / "terminal64.exe").write_text("")
        library.save(self.base, "ema-robot", text="EMA cross", executor="robot", symbols=["EURUSD"], limits={"max_positions": 1})
        library.save(self.base, "claude-one", text="Rules", symbols=["XAUUSD"])

    def tearDown(self):
        self.tmp.cleanup()

    def run_calls(self, steps, state="", **settings):
        env = dict(MT5_AUTOTRADE_DIR=self.base, FAKE_MT5_FOLDER=str(self.main), FAKE_MT5_COMMON=str(self.common),
                   MT5_ROBOT_EXEC=str(FAKE / "mt5_exec.py"), **settings)
        return calls(steps, state=state, settings=env)

    def compile(self, code=ROBOT, sid="ema-robot"):
        return self.run_calls([("compile_robot", {"id": sid, "code": code})])[0]

    def test_code_is_checked_before_compiling(self):
        for bad, why in [(ROBOT.replace("ClaudeBuy(", "OrderSend("), "OrderSend"), (ROBOT + "\nCTrade t;", "CTrade"),
                         ("#include <Trade/Trade.mqh>\n" + ROBOT, "Trade library"), ('#import "kernel32.dll"\n' + ROBOT, "#import"),
                         (ROBOT + "\n#define CLAUDE_MAX_VOLUME 5", "CLAUDE_"), (ROBOT.replace("OnTick", "OnTock"), "OnTick"),
                         (ROBOT.replace("ClaudeNewBar(_Symbol, CLAUDE_TIMEFRAME)", "true"), "ClaudeNewBar"),
                         (ROBOT + '\nvoid f() { WebRequest("GET", "x", "", 0, a, b, c); }', "network"),
                         (ROBOT + "\nvoid g() { ClaudeOpen_(ORDER_TYPE_BUY, _Symbol, 1, 0, 0, 0, 0, \"\"); }", "internal")]:
            text, err = self.compile(bad)
            self.assertTrue(err and text.startswith("CODE_REFUSED"), text)
            self.assertIn(why, text)
        self.assertFalse(self.compile(ROBOT + '\nstring s = "OrderSend";')[1], "in a string or comment it is only text")

    def test_compile_errors_use_the_robots_own_line_numbers(self):
        code = ROBOT.replace("input double Lots = 0.01;", "input double Lots = 0.01 oops")
        data, err = self.compile(code)
        self.assertFalse(err, data)
        self.assertFalse(data["ok"])
        self.assertEqual(data["errors"][0]["line"], 2)
        self.assertEqual(library.get(self.base, "ema-robot")["robot"]["compiled"], None)

    def test_compile_writes_limits_and_guard(self):
        data, err = self.compile()
        self.assertTrue(data["ok"], data)
        self.assertEqual(data["robot_version"], 1)
        source = (self.main / "MQL5" / "Experts" / "ClaudeMT5" / "ema-robot.mq5").read_text()
        for line in ['#define CLAUDE_STRATEGY "ema-robot"', "#define CLAUDE_MAGIC 26121001", '#define CLAUDE_SYMBOLS "EURUSD"',
                     "#define CLAUDE_MAX_VOLUME 0.10", "#define CLAUDE_MAX_POSITIONS 1", "#define CLAUDE_REQUIRE_SL true",
                     "#define CLAUDE_ALLOW_LIVE false", "#include <ClaudeMT5/Guard.mqh>"]:
            self.assertIn(line, source)
        self.assertTrue(source.endswith(ROBOT))
        self.assertIn("ClaudeBuy", (self.main / "MQL5" / "Include" / "ClaudeMT5" / "Guard.mqh").read_text())
        self.assertTrue(Path(self.base, "strategies", "ema-robot", "robot", "v1.mq5").exists())
        text, _ = self.compile(sid="claude-one")
        self.assertTrue(text.startswith("NOT_A_ROBOT"), text)

    def test_backtest(self):
        text, _ = self.run_calls([("backtest_robot", {"id": "ema-robot"})])[0]
        self.assertTrue(text.startswith("NOT_COMPILED"), text)
        saved = self.tester / "MQL5" / "Profiles" / "Tester" / "ema-robot.set"
        saved.parent.mkdir(parents=True)
        saved.write_text("Lots=0.5")
        (compiled, _), (data, err) = self.run_calls([("compile_robot", {"id": "ema-robot", "code": ROBOT}),
                                                    ("backtest_robot", {"id": "ema-robot", "from": "2026-06-01", "to": "2026-12-01", "deposit": 500})])
        self.assertFalse(err, data)
        self.assertEqual((data["summary"]["net_profit"], data["summary"]["profit_factor"], data["summary"]["trades"]), (-28.91, 0.58, 57))
        self.assertEqual((data["summary"]["won_percent"], data["summary"]["max_equity_drawdown_percent"], data["summary"]["bars"]), (21.05, 8.72, 3143))
        self.assertEqual(data["guard_refusals"], {"VOLUME_LIMIT": 1})
        self.assertEqual((data["status"], data["robot_version"]), ("tested", 1))
        ini = (self.tester / "args.txt").read_text()
        for line in ["Expert=ClaudeMT5\\ema-robot.ex5", "Symbol=EURUSD", "Period=H1", "Model=1", "FromDate=2026.06.01", "ToDate=2026.12.01", "Deposit=500", "ShutdownTerminal=1"]:
            self.assertIn(line, ini)
        self.assertFalse(saved.exists(), "the last run's inputs are not reused")
        self.assertTrue((self.tester / "Config" / "accounts.dat").exists(), "the tester copy gets the accounts")
        self.assertTrue((self.tester / "MQL5" / "Experts" / "ClaudeMT5" / "ema-robot.ex5").exists())
        listed, _ = self.run_calls([("list_strategies", {"ids": ["ema-robot"], "include_text": True})])[0]
        mine = listed["strategies"][0]
        self.assertEqual(len(mine["backtests"]), 1)
        self.assertEqual(mine["robot_code"], ROBOT)
        self.assertEqual(mine["last_backtest"]["summary"]["trades"], 57)
        # new rules: the robot and its backtest are for the old ones
        library.save(self.base, "ema-robot", text="EMA cross, version 2")
        self.assertEqual(library.get(self.base, "ema-robot")["status"], "draft")
        text, _ = self.run_calls([("backtest_robot", {"id": "ema-robot"})])[0]
        self.assertTrue(text.startswith("NOT_COMPILED"), text)

    def test_backtest_arguments(self):
        self.compile()
        for args, code in [({"from": "2026-13-01"}, "INVALID_REQUEST"), ({"from": "2026-12-01", "to": "2026-06-01"}, "INVALID_REQUEST"),
                           ({"symbol": "XAUUSD"}, "SYMBOL_NOT_IN_STRATEGY"), ({"model": "magic"}, "INVALID_REQUEST")]:
            text, _ = self.run_calls([("backtest_robot", dict(args, id="ema-robot"))])[0]
            self.assertTrue(text.startswith(code), (args, text))
        (self.tester / "terminal64.exe").unlink()
        text, _ = self.run_calls([("backtest_robot", {"id": "ema-robot"})])[0]
        self.assertTrue(text.startswith("TESTER_NOT_READY"), text)

    def build(self):
        self.run_calls([("compile_robot", {"id": "ema-robot", "code": ROBOT}), ("backtest_robot", {"id": "ema-robot"})])

    def test_backtest_progress_and_the_real_cause_of_a_failure(self):
        self.compile()
        env = dict(MT5_AUTOTRADE_DIR=self.base, FAKE_MT5_FOLDER=str(self.main), FAKE_MT5_COMMON=str(self.common),
                   MT5_ROBOT_EXEC=str(FAKE / "mt5_exec.py"))
        ask = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
               "params": {"name": "backtest_robot", "arguments": {"id": "ema-robot"}, "_meta": {"progressToken": "t1"}}}
        replies = session([INIT, INITIALIZED, ask], settings=env)
        notes = [r["params"] for r in replies if r.get("method") == "notifications/progress"]
        self.assertTrue(notes and all(n["progressToken"] == "t1" for n in notes), replies)
        self.assertEqual([n["message"] for n in notes[:2]], ["Checking the price history", "Starting the tester copy of MT5"])
        self.assertFalse(replies[-1]["result"].get("isError"), replies[-1])
        # a tester copy with no account stops at once: say so, and how to fix it
        text, err = self.run_calls([("backtest_robot", {"id": "ema-robot"})], FAKE_TESTER="nologin", DISPLAY=":99")[0]
        self.assertTrue(err and text.startswith("BACKTEST_FAILED"), text)
        self.assertIn("mt5 login", text)

    def test_backtest_checks_the_price_history_first(self):
        self.compile()
        ask = [("backtest_robot", {"id": "ema-robot", "from": "2026-01-01", "to": "2026-06-01"})]
        for first, words in [("2026-03-02", "from 2026-03-02 or later"), ("2026-09-01", "after that day")]:
            text, err = self.run_calls(ask, FAKE_HISTORY_FROM=first)[0]
            self.assertTrue(err and text.startswith("NO_HISTORY"), text)
            self.assertIn(words, text)
        self.assertFalse((self.tester / "args.txt").exists(), "refused before the tester starts")
        for first in ("2026-01-05", "unknown"):  # a holiday; not downloaded yet
            data, err = self.run_calls(ask, FAKE_HISTORY_FROM=first)[0]
            self.assertFalse(err, data)
            self.assertNotIn("history_note", data)
        data, err = self.run_calls(ask, FAKE_M1_FROM="2026.04.01")[0]
        self.assertFalse(err, data)
        self.assertIn("2026-04-01", data["history_note"])

    def test_a_report_of_nothing_is_a_failure(self):
        self.compile()
        for model, words in [("real_ticks", "ohlc_m1"), ("ohlc_m1", "no history data")]:
            text, err = self.run_calls([("backtest_robot", {"id": "ema-robot", "model": model})], FAKE_TESTER="noticks")[0]
            self.assertTrue(err and text.startswith("BACKTEST_FAILED"), text)
            self.assertIn(words, text)
        self.assertEqual(library.get(self.base, "ema-robot")["status"], "draft", "not tested")

    def test_backtest_time_estimate_and_only_this_runs_messages(self):
        self.compile()
        ask = [("backtest_robot", {"id": "ema-robot", "from": "2026-01-01", "to": "2026-06-01"})]
        first, _ = self.run_calls(ask)[0]
        self.assertEqual((first["estimated_seconds"], first["test_seconds"]), (None, 1.5))
        second, _ = self.run_calls(ask)[0]
        self.assertEqual(second["estimated_seconds"], first["seconds"])
        self.assertEqual(second["guard_refusals"], {"VOLUME_LIMIT": 1}, "not the earlier run's too")

    def test_estimate_and_time_left(self):
        day = datetime.date(2026, 1, 1)
        run = {"strategy": "a", "symbol": "EURUSD", "model": "ohlc_m1", "run": "1", "seconds": 30, "test_seconds": 10, "days": 100}
        other = dict(run, strategy="b", symbol="XAUUSD", run="2", seconds=70, test_seconds=50)
        ask = lambda sid, symbol, model="ohlc_m1", days=200: robots.estimate([run, other], sid, symbol, model, day, day + datetime.timedelta(days=days))
        self.assertEqual(ask("a", "EURUSD"), (40, 20))
        self.assertEqual(ask("new", "XAUUSD"), (120, 100))
        self.assertIsNone(ask("a", "EURUSD", "real_ticks"))
        said = []
        with mock.patch.object(robots.time, "time") as clock:
            clock.return_value = 1000
            progress = robots._Progress(said.append, (40, 20))
            for now, stage in [(1000, "Starting"), (1010, "Testing"), (1012, "Testing"), (1021, "Testing"), (1045, "Testing")]:
                clock.return_value = now
                progress.update(stage)
            progress = robots._Progress(said.append, None)
            for now, stage in [(1000, "Downloading price history: 20% history downloaded"), (1010, "Downloading price history: 40% history downloaded"), (1040, "Testing")]:
                clock.return_value = now
                progress.update(stage)
        self.assertEqual(said, ["Starting (about 40 s left)", "Testing (about 30 s left)", "Testing (about 20 s left)",
                                "Downloading price history: 20% history downloaded",
                                "Downloading price history: 40% history downloaded (about 30 s left)", "Testing"])

    def test_activation_needs_a_backtest(self):
        text, _ = self.run_calls([("set_strategy_status", {"id": "ema-robot", "status": "active"})])[0]
        self.assertTrue(text.startswith("ROBOT_NOT_TESTED"), text)
        self.compile()
        text, _ = self.run_calls([("set_strategy_status", {"id": "ema-robot", "status": "active"})])[0]
        self.assertTrue(text.startswith("ROBOT_NOT_TESTED"), "compiled is not enough")

    def test_activate_puts_the_tested_version_live(self):
        self.build()
        live = self.main / "MQL5" / "Experts" / "ClaudeMT5" / "live" / "ema-robot.ex5"
        flag = self.common / "Files" / "ClaudeMT5" / "ema-robot.finishing"
        data, err = self.run_calls([("set_strategy_status", {"id": "ema-robot", "status": "active"})])[0]
        self.assertFalse(err, data)
        self.assertEqual((data["strategy"]["status"], data["strategy"]["live"]["robot_version"]), ("active", 1))
        self.assertTrue(live.exists())
        self.assertIn("mt5 robots apply", data["note"])
        # a new compile does not touch the live robot, and it is not tested
        live.write_bytes(b"TESTED")
        self.compile(ROBOT + "\n// v2")
        self.assertEqual(live.read_bytes(), b"TESTED")
        self.assertFalse(library.robot_tested(library.get(self.base, "ema-robot")))
        # pausing: the Guard's finishing flag, with no restart
        data, _ = self.run_calls([("set_strategy_status", {"id": "ema-robot", "status": "paused"})], state="strategy_trades")[0]
        self.assertEqual(data["strategy"]["status"], "finishing")
        self.assertTrue(flag.exists())
        self.assertEqual([m["id"] for m in library.working_robots(self.base)], ["ema-robot"], "still runs while finishing")

    def test_changed_limits_need_a_new_compile(self):
        self.build()
        text, _ = self.run_calls([("set_strategy_status", {"id": "ema-robot", "status": "active"})], MT5_MAX_VOLUME="0.5")[0]
        self.assertTrue(text.startswith("LIMITS_CHANGED"), text)
        library.save(self.base, "ema-robot", limits={"max_positions": 2})
        text, _ = self.run_calls([("set_strategy_status", {"id": "ema-robot", "status": "active"})])[0]
        self.assertTrue(text.startswith("LIMITS_CHANGED"), text)

    def test_not_in_unattended_runs(self):
        run = {"MT5_UNATTENDED_TRADING": "true", "MT5_AUTONOMOUS_RUN": "1"}
        for step in [("compile_robot", {"id": "ema-robot", "code": ROBOT}), ("backtest_robot", {"id": "ema-robot"})]:
            text, _ = self.run_calls([step], **run)[0]
            self.assertTrue(text.startswith("NOT_IN_UNATTENDED_RUN"), text)


ROBOTS_CLI = ROOT / "plugins" / "mt5" / "scripts" / "robots.py"


@unittest.skipIf(os.name == "nt", "Linux scripts")
class RobotProfile(unittest.TestCase):
    """scripts/robots.py: the chart profile and start settings MT5 is started with."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.prefix = root / "prefix"
        self.mt5 = self.prefix / "drive_c" / "Program Files" / "MetaTrader 5"
        (self.mt5 / "Config").mkdir(parents=True)
        (self.mt5 / "terminal64.exe").write_text("")
        (self.prefix / "drive_c" / "Program Files" / "MetaTrader 5 Tester").mkdir()
        (self.prefix / "drive_c" / "Program Files" / "MetaTrader 5 Tester" / "terminal64.exe").write_text("")
        (self.mt5 / "Config" / "common.ini").write_text("[Charts]\r\nProfileLast=Euro\r\n", encoding="utf-16")
        self.base = root / "lib"
        self.claude = root / "claude"
        self.claude.mkdir()
        self.env = dict(os.environ, MT5_WINEPREFIX=str(self.prefix), MT5_AUTOTRADE_DIR=str(self.base), CLAUDE_CONFIG_DIR=str(self.claude), USER="me")
        library.save(str(self.base), "gold-robot", text="r", executor="robot", symbols=["XAUUSD", "XAGUSD"], timeframe="H4")
        meta = library.get(str(self.base), "gold-robot")
        meta.update(status="active", live={"robot_version": 3, "since": "x"})
        (self.base / "strategies" / "gold-robot" / "strategy.json").write_text(json.dumps(meta))
        live = self.mt5 / "MQL5" / "Experts" / "ClaudeMT5" / "live"
        live.mkdir(parents=True)
        (live / "gold-robot.ex5").write_text("x")

    def tearDown(self):
        self.tmp.cleanup()

    def settings(self, **options):
        (self.claude / "settings.json").write_text(json.dumps({"pluginConfigs": {"mt5@x": {"options": options}}}))

    def run_py(self, code):
        load = f"import importlib.util as u; s = u.spec_from_file_location('robots_cli', {str(ROBOTS_CLI)!r}); m = u.module_from_spec(s); s.loader.exec_module(m); globals().update(vars(m))"
        out = subprocess.run([sys.executable, "-c", f"{load}\n{code}"],
                             capture_output=True, text=True, env=self.env, timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        return out.stdout

    def test_files_for_working_robots(self):
        self.settings(allow_trading=True, unattended_trading=True)
        out = self.run_py("f = mt5_folder(); r, why = wanted(f); write_files(f, r); print(signature(r), why, f)")
        self.assertIn("gold-robot:v3 None", out)
        self.assertNotIn("Tester", out)
        chart = (self.mt5 / "MQL5" / "Profiles" / "Charts" / "ClaudeRobots" / "chart01.chr").read_text(encoding="utf-16")
        for line in ["symbol=XAUUSD", "period_type=1", "period_size=4", "name=gold-robot", "path=Experts\\ClaudeMT5\\live\\gold-robot.ex5", "expertmode=1"]:
            self.assertIn(line, chart)
        start = (self.mt5 / "claude-start.ini").read_text()
        self.assertIn("Enabled=1", start)
        self.assertIn("ProfileLast=ClaudeRobots", start)
        self.assertEqual((self.base / "user-profile").read_text(), "Euro")

    def test_no_robots_without_both_settings(self):
        self.settings(allow_trading=True)
        out = self.run_py("f = mt5_folder(); r, why = wanted(f); write_files(f, r); print(signature(r), '|', why)")
        self.assertIn("none | allow_trading and unattended_trading", out)
        self.assertFalse((self.mt5 / "MQL5" / "Profiles" / "Charts" / "ClaudeRobots" / "chart01.chr").exists())
        start = (self.mt5 / "claude-start.ini").read_text()
        self.assertIn("ProfileLast=Euro", start, "the user's own profile comes back")
        self.assertNotIn("Enabled=1", start)

    def logs(self, journal, robot):
        day = __import__("time").strftime("%Y%m%d")
        for sub, lines in (("logs", journal), (os.path.join("MQL5", "logs"), robot)):
            (self.mt5 / sub).mkdir(parents=True, exist_ok=True)
            (self.mt5 / sub / f"{day}.log").write_text("\r\n".join(lines) + "\r\n", encoding="utf-16")

    def test_summary_and_missing_robots(self):
        self.settings(allow_trading=True, unattended_trading=True)
        self.logs(["AA\t0\t00:00:01.000\tTerminal\tMetaTrader 5 x64 build 6380 started for MetaQuotes Ltd.",
                   "AB\t0\t00:00:05.000\tExperts\texpert gold-robot (XAUUSD,H4) loaded successfully"],
                  ["CC\t0\t09:00:00.000\tgold-robot (XAUUSD,H4)\tClaudeMT5 OPENED ORDER_TYPE_BUY XAUUSD 0.01 lots",
                   "CC\t0\t13:00:00.000\tgold-robot (XAUUSD,H4)\tClaudeMT5 REFUSED DAILY_LOSS_LIMIT: today's result -30.00",
                   "CC\t0\t13:00:01.000\tgold-robot (XAUUSD,H4)\tClaudeMT5 REFUSED DAILY_LOSS_LIMIT: today's result -31.00",
                   "CC\t0\t14:00:00.000\tgold-robot (XAUUSD,H4)\tarray out of range in 'gold-robot.mq5' (40,12)",
                   "CC\t0\t14:00:00.000\tother (EURUSD,H1)\tClaudeMT5 OPENED something"])
        out = self.run_py("print(activity(mt5_folder(), 'gold-robot', 1)); print(missing(mt5_folder(), wanted(mt5_folder())[0]))")
        self.assertIn("{'opened': 1, 'refused daily_loss_limit': 2}", out)
        self.assertIn("array out of range", out)
        self.assertIn("{'loaded': 1, 'removed': 0}", out)
        self.assertTrue(out.strip().endswith("[]"), "loaded: nothing missing")
        out = subprocess.run([sys.executable, str(ROBOTS_CLI), "summary", "2"], capture_output=True, text=True, env=self.env, timeout=30).stdout
        self.assertIn("gold-robot: active, live v3, XAUUSD,XAGUSD H4", out)
        self.assertIn("opened 1, refused daily_loss_limit 2", out)
        self.assertIn("ATTENTION: gold-robot was refused by limits: daily_loss_limit 2x", out)
        self.assertIn("ATTENTION: gold-robot printed errors", out)
        # removed from MT5 later: missing
        self.logs(["AA\t0\t00:00:01.000\tTerminal\tMetaTrader 5 x64 build 6380 started for MetaQuotes Ltd.",
                   "AB\t0\t00:00:05.000\tExperts\texpert gold-robot (XAUUSD,H4) loaded successfully",
                   "AC\t0\t00:10:00.000\tExperts\texpert gold-robot (XAUUSD,H4) removed"], [])
        out = self.run_py("print(missing(mt5_folder(), wanted(mt5_folder())[0]))")
        if __import__("time").localtime().tm_hour * 3600 > 600:  # MT5 "started" at 00:00:01 today, over 3 minutes ago
            self.assertIn("['gold-robot']", out)

    def test_robots_loaded_on_an_earlier_day(self):
        """MT5 starts a new journal at midnight: robots loaded before are still loaded."""
        self.settings(allow_trading=True, unattended_trading=True)
        logs = self.mt5 / "logs"
        logs.mkdir()
        start = "AA\t0\t10:00:00.000\tTerminal\tMetaTrader 5 x64 build 6411 started for MetaQuotes Ltd."
        load = "AB\t0\t10:00:05.000\tExperts\texpert gold-robot (XAUUSD,H4) loaded successfully"
        gone = "AC\t0\t00:00:01.000\tExperts\texpert gold-robot (XAUUSD,H4) removed"
        net = "AD\t0\t00:00:01.000\tNetwork\tconnection lost"

        def check(expected, *days):  # days: the files' lines, today's first
            for old in logs.iterdir():
                old.unlink()
            for back, lines in enumerate(days):
                if lines:
                    day = (datetime.date.today() - datetime.timedelta(days=back)).strftime("%Y%m%d")
                    (logs / f"{day}.log").write_text("\r\n".join(lines) + "\r\n", encoding="utf-16")
            self.assertEqual(self.run_py("print(missing(mt5_folder(), wanted(mt5_folder())[0]))").strip(), expected, days)

        check("[]", None, None, [start, load])              # just after midnight: no file for today yet
        check("[]", [net], [net], [start, load])            # running for days
        check("['gold-robot']", [gone], None, [start, load])  # really removed today
        check("['gold-robot']", [net], None, [start, load, start])  # the last start did not load it

    def test_finished_robot_is_settled_and_leaves(self):
        self.settings(allow_trading=True, unattended_trading=True)
        meta = library.get(str(self.base), "gold-robot")
        meta.update(status="finishing", then="retired")
        (self.base / "strategies" / "gold-robot" / "strategy.json").write_text(json.dumps(meta))
        common = self.prefix / "drive_c" / "users" / "me" / "AppData" / "Roaming" / "MetaQuotes" / "Terminal" / "Common" / "Files" / "ClaudeMT5"
        common.mkdir(parents=True)
        out = self.run_py("print(settle_finished()); print(signature(wanted(mt5_folder())[0]))")
        self.assertIn("[]", out, "not finished yet: nothing settled")
        self.assertIn("gold-robot:v3", out, "a finishing robot keeps running")
        (common / "gold-robot.finishing").write_text("x")
        (common / "gold-robot.finished").write_text("x")
        out = self.run_py("print(settle_finished()); print(signature(wanted(mt5_folder())[0]))")
        self.assertIn("gold-robot finished its open trades: it is retired now", out)
        self.assertTrue(out.strip().endswith("none"), "it leaves MT5 at the next apply")
        self.assertEqual(library.get(str(self.base), "gold-robot")["status"], "retired")
        self.assertFalse((common / "gold-robot.finished").exists())
        self.assertFalse((common / "gold-robot.finishing").exists())

    def test_status_text(self):
        self.settings(allow_trading=True, unattended_trading=True)
        out = subprocess.run([sys.executable, str(ROBOTS_CLI)], capture_output=True, text=True, env=self.env, timeout=30).stdout
        self.assertIn("gold-robot", out)
        self.assertIn("not loaded", out)
        self.assertIn("mt5 robots apply", out)


HOOK = ROOT / "plugins" / "mt5" / "scripts" / "confirm_trade.py"


def hook(event, env=None):
    text = event if isinstance(event, str) else json.dumps(event)
    clean = {k: v for k, v in os.environ.items() if not k.startswith(("MT5_", "CLAUDE_PLUGIN_OPTION_"))}
    out = subprocess.run([sys.executable, "-I", str(HOOK)], input=text, capture_output=True, text=True, timeout=30, env=dict(clean, **(env or {})))
    return json.loads(out.stdout)["hookSpecificOutput"] if out.stdout.strip() else None


class ConfirmHook(unittest.TestCase):
    def test_every_trade_tool_asks(self):
        for tool in TRADE_TOOLS:
            for prefix in ("mcp__plugin_mt5_mt5__", "mcp__mt5__"):
                decision = hook({"tool_name": prefix + tool, "tool_input": {"ticket": 1, "symbol": "EURUSD", "side": "buy", "volume": 0.01}})
                self.assertEqual(decision["permissionDecision"], "ask", prefix + tool)

    def test_unattended_run_is_allowed_only_with_both(self):
        event = {"tool_name": "mcp__plugin_mt5_mt5__place_market_order", "tool_input": {"symbol": "EURUSD", "side": "buy", "volume": 0.01, "stop_loss": 1.08}}
        for env in ({"MT5_AUTONOMOUS_RUN": "1"}, {"CLAUDE_PLUGIN_OPTION_UNATTENDED_TRADING": "true"},
                    {"CLAUDE_PLUGIN_OPTION_UNATTENDED_TRADING": "false", "MT5_AUTONOMOUS_RUN": "1"},
                    {"CLAUDE_PLUGIN_OPTION_TRADING_MODE": "claude", "MT5_AUTONOMOUS_RUN": "1"}):
            self.assertEqual(hook(event, env)["permissionDecision"], "ask", env)
        decision = hook(event, {"CLAUDE_PLUGIN_OPTION_UNATTENDED_TRADING": "true", "MT5_AUTONOMOUS_RUN": "1"})
        self.assertEqual(decision["permissionDecision"], "allow")
        self.assertIn("BUY 0.01 lots EURUSD", decision["permissionDecisionReason"])

    def test_hook_matcher_covers_every_trade_tool(self):
        matcher = json.loads((ROOT / "plugins/mt5/hooks/hooks.json").read_text())["hooks"]["PreToolUse"][0]["matcher"]
        for tool in TRADE_TOOLS:
            self.assertRegex("mcp__plugin_mt5_mt5__" + tool, matcher)
        for tool in READ_TOOLS:
            self.assertNotRegex("mcp__plugin_mt5_mt5__" + tool, matcher)

    def test_summaries(self):
        d = hook({"tool_name": "mcp__plugin_mt5_mt5__place_market_order", "tool_input": {"symbol": "EURUSD", "side": "buy", "volume": 0.05, "stop_loss": 1.083}})
        self.assertIn("BUY 0.05 lots EURUSD at market, stop loss 1.083", d["permissionDecisionReason"])
        d = hook({"tool_name": "mcp__plugin_mt5_mt5__modify_position", "tool_input": {"ticket": 111, "stop_loss": None}})
        self.assertIn("stop loss REMOVED", d["permissionDecisionReason"])
        d = hook({"tool_name": "mcp__plugin_mt5_mt5__close_position", "tool_input": {"ticket": 111}})
        self.assertIn("CLOSE position 111 (all of it)", d["permissionDecisionReason"])

    def test_read_tools_pass_and_garbage_asks(self):
        self.assertIsNone(hook({"tool_name": "mcp__plugin_mt5_mt5__get_account", "tool_input": {}}))
        self.assertEqual(hook("not json")["permissionDecision"], "ask")


MT5_CLI = ROOT / "plugins" / "mt5" / "scripts" / "mt5"


@unittest.skipIf(os.name == "nt", "Linux scripts")
class Mt5Command(unittest.TestCase):
    """The short "mt5" command and its launcher in ~/.local/bin, with a throwaway HOME."""

    def setUp(self):
        self.home = tempfile.TemporaryDirectory()
        self.env = {"HOME": self.home.name, "PATH": os.environ["PATH"]}

    def tearDown(self):
        self.home.cleanup()

    def run_cli(self, *args, program=None):
        return subprocess.run([str(program or MT5_CLI), *args], capture_output=True, text=True, env=self.env, timeout=30)

    def test_strategy_command(self):
        out = self.run_cli("strategy", "list")
        self.assertIn("No strategies yet", out.stdout)
        base = Path(self.home.name, ".mt5-autotrade")
        library.save(str(base), "trend-eur", text="Rules", symbols=["EURUSD"])
        self.assertIn("trend-eur", self.run_cli("strategy", "list").stdout)
        out = self.run_cli("strategy", "activate", "trend-eur")
        self.assertIn("is active", out.stdout)
        out = self.run_cli("strategy", "pause", "trend-eur")
        self.assertIn("opens nothing new", out.stdout)
        out = self.run_cli("strategy", "show", "nope")
        self.assertEqual(out.returncode, 1)
        self.assertIn("STRATEGY_NOT_FOUND", out.stdout)

    def test_help_and_unknown(self):
        out = self.run_cli("help")
        self.assertEqual(out.returncode, 0)
        self.assertIn("mt5 login", out.stdout)
        self.assertNotIn("set -uo", out.stdout)
        self.assertEqual(self.run_cli("nope").returncode, 2)

    def test_link_writes_a_launcher_that_finds_the_plugin(self):
        out = self.run_cli("link")
        self.assertEqual(out.returncode, 0, out.stderr)
        launcher = Path(self.home.name, ".local/bin/mt5")
        recorded = Path(self.home.name, ".mt5-autotrade/plugin-root")
        self.assertEqual(recorded.read_text().strip(), str(ROOT / "plugins" / "mt5"))
        self.assertEqual(self.run_cli("where", program=launcher).stdout.strip(), str(ROOT / "plugins" / "mt5"))

    def fake_copy(self, folder, version, name):
        folder = Path(self.home.name, folder)
        (folder / "scripts").mkdir(parents=True)
        (folder / ".claude-plugin").mkdir()
        (folder / ".claude-plugin/plugin.json").write_text(json.dumps({"name": "mt5", "version": version}, indent=2))
        (folder / "scripts/mt5").write_text(f"#!/usr/bin/env bash\necho {name}-$1\n")
        (folder / "scripts/mt5").chmod(0o755)
        return folder

    def test_launcher_follows_an_update(self):
        self.run_cli("link")
        launcher = Path(self.home.name, ".local/bin/mt5")
        recorded = Path(self.home.name, ".mt5-autotrade/plugin-root")
        # Claude Code moved the plugin to a new version folder: the recorded one is gone.
        recorded.write_text("/gone/0.3.0\n")
        self.fake_copy(".claude/plugins/cache/bonkoungou/mt5/0.3.1", "0.3.1", "moved")
        self.assertEqual(self.run_cli("where", program=launcher).stdout.strip(), "moved-where")
        # The recorded folder still exists, but a newer version was installed since (no restart):
        # the newer one runs.
        old = self.fake_copy(".claude/plugins/cache/bonkoungou/mt5/0.3.0", "0.3.0", "old")
        recorded.write_text(f"{old}\n")
        self.assertEqual(self.run_cli("where", program=launcher).stdout.strip(), "moved-where")
        # Updated later with bcode: its newer copy wins.
        self.fake_copy(".local/share/bcode/plugins/cache/bonkoungou/mt5/0.10.0", "0.10.0", "bcode")
        self.assertEqual(self.run_cli("where", program=launcher).stdout.strip(), "bcode-where")
        # Same version as the recorded folder (a development copy): the recorded one stays.
        dev = self.fake_copy("dev/mt5", "0.10.0", "dev")
        recorded.write_text(f"{dev}\n")
        self.assertEqual(self.run_cli("where", program=launcher).stdout.strip(), "dev-where")

    def test_runner_follows_an_update(self):
        cache = Path(self.home.name, ".claude/plugins/cache/bonkoungou/mt5")

        def install(version):
            shutil.copytree(ROOT / "plugins" / "mt5", cache / version, ignore=shutil.ignore_patterns("__pycache__"))
            manifest = cache / version / ".claude-plugin/plugin.json"
            manifest.write_text(re.sub(r'"version": "[^"]*"', f'"version": "{version}"', manifest.read_text()))
            return cache / version

        def run(root):
            """The loop's first seconds, and the log it wrote."""
            logs = Path(self.home.name, ".mt5-autotrade/logs")
            shutil.rmtree(logs, ignore_errors=True)
            subprocess.run(["timeout", "6", "bash", str(root / "scripts/autotrade.sh"), "run"], capture_output=True, env=dict(self.env, USER="me"), timeout=30)
            return "".join(p.read_text() for p in logs.glob("*.log"))

        old = install("1.9.0")
        self.run_cli("link", program=old / "scripts/mt5")
        log = run(old)
        self.assertEqual((log.count("started"), "updated" in log), (1, False), log)
        new = install("1.10.0")
        log = run(old)
        self.assertIn("plugin updated from 1.9.0 to 1.10.0", log)
        self.assertEqual((log.count("runner 1.9.0 started"), log.count("runner 1.10.0 started")), (1, 1), log)
        # an update not fully there yet does not replace a runner that works
        (new / "scripts/autotrade.sh").write_text("case x in")
        log = run(old)
        self.assertEqual((log.count("started"), "updated" in log), (1, False), log)

    def test_quiet_link_only_records(self):
        self.run_cli("link", "--quiet")
        self.assertTrue(Path(self.home.name, ".mt5-autotrade/plugin-root").exists())
        self.assertFalse(Path(self.home.name, ".local/bin/mt5").exists())
        # Once linked, each start refreshes the launcher, silently.
        self.run_cli("link")
        launcher = Path(self.home.name, ".local/bin/mt5")
        launcher.write_text("old launcher")
        out = self.run_cli("link", "--quiet")
        self.assertEqual(out.stdout, "")
        self.assertIn("sort -V", launcher.read_text())


class Manifests(unittest.TestCase):
    def test_json_files_parse(self):
        for path in [ROOT / ".claude-plugin/marketplace.json", ROOT / "plugins/mt5/.claude-plugin/plugin.json", ROOT / "plugins/mt5/.mcp.json"]:
            json.loads(path.read_text())

    def test_settings_reach_the_server(self):
        options = json.loads((ROOT / "plugins/mt5/.claude-plugin/plugin.json").read_text())["userConfig"]
        env = json.loads((ROOT / "plugins/mt5/.mcp.json").read_text())["mcpServers"]["mt5"]["env"]
        self.assertEqual(sorted(env.values()), sorted("${user_config.%s}" % k for k in options))
        self.assertFalse(options["allow_trading"]["default"])
        self.assertFalse(options["allow_live"]["default"])

    def test_license_and_session_hook(self):
        self.assertIn("MIT License", (ROOT / "LICENSE").read_text())
        self.assertEqual(json.loads((ROOT / "plugins/mt5/.claude-plugin/plugin.json").read_text())["license"], "MIT")
        hooks = json.loads((ROOT / "plugins/mt5/hooks/hooks.json").read_text())["hooks"]
        self.assertIn("link --quiet", hooks["SessionStart"][0]["hooks"][0]["command"])

    def test_skill_front_matter(self):
        text = (ROOT / "plugins/mt5/skills/trading-mt5-safely/SKILL.md").read_text()
        self.assertRegex(text, r"^---\nname: trading-mt5-safely\ndescription: .+\n---\n")

    def test_commands_have_descriptions(self):
        for path in (ROOT / "plugins/mt5/commands").glob("*.md"):
            self.assertRegex(path.read_text(), re.compile(r"^---\ndescription: .+\n", re.M), path.name)


@unittest.skipIf(os.name == "nt", "Linux scripts")
class Screen(unittest.TestCase):
    """PC or VPS: only a machine with a display manager waits for a desktop login."""

    def has_desktop(self, default, dm_enabled, dm_unit):
        with tempfile.TemporaryDirectory() as d:
            fake = Path(d, "systemctl")
            fake.write_text("#!/bin/sh\n"
                            f'[ "$1" = get-default ] && {{ echo {default}; exit 0; }}\n'
                            f'[ "$1" = is-enabled ] && exit {0 if dm_enabled else 1}\nexit 1\n')
            fake.chmod(0o755)
            unit = Path(d, "dm.service")
            if dm_unit:
                unit.write_text("x")
            env = dict(os.environ, PATH=f"{d}:{os.environ['PATH']}", MT5_DM_UNIT=str(unit), MT5_SCREEN="auto")
            script = ROOT / "plugins/mt5/scripts/display.sh"
            r = subprocess.run(["bash", "-c", f'source "{script}"; mt5_has_desktop'], env=env)
            return r.returncode == 0

    def test_cloud_server_with_graphical_target_is_a_vps(self):
        self.assertFalse(self.has_desktop("graphical.target", False, False))

    def test_pc_with_a_display_manager_is_a_desktop(self):
        self.assertTrue(self.has_desktop("graphical.target", False, True))
        self.assertTrue(self.has_desktop("graphical.target", True, False))

    def test_text_mode_is_a_vps(self):
        self.assertFalse(self.has_desktop("multi-user.target", True, True))


if __name__ == "__main__":
    unittest.main()
