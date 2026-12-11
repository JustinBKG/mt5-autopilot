"""End-to-end tests: start the server as Claude Code would (one process, MCP on stdin/stdout),
with tests/fake/MetaTrader5.py in place of the real package."""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SERVER = ROOT / "plugins" / "mt5" / "server" / "mt5_server.py"
FAKE = Path(__file__).resolve().parent / "fake"


def session(messages, state="", fake=True, settings=None):
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH" and not k.startswith(("MT5_", "FAKE_MT5"))}
    env["FAKE_MT5_STATE"] = state
    env.update(settings or {})
    if fake:
        env["PYTHONPATH"] = str(FAKE)
    text = "".join(json.dumps(m) + "\n" for m in messages)
    out = subprocess.run([sys.executable, str(SERVER)], input=text, capture_output=True, text=True, env=env, timeout=30)
    return [json.loads(line) for line in out.stdout.splitlines() if line.strip()]


READ_TOOLS = {"terminal_status", "get_account", "list_positions", "list_orders", "get_quote", "get_candles", "get_history", "list_symbols", "trading_settings", "preview_order"}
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
    return [_decode(r["result"]) for r in session(messages, state, fake, settings)[1:]]


def call(name, args=None, state="", fake=True, settings=None):
    return calls([(name, args)], state, fake, settings)[0]


class Protocol(unittest.TestCase):
    def test_handshake_and_tool_list(self):
        replies = session([INIT, INITIALIZED, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, {"jsonrpc": "2.0", "id": 2, "method": "ping"}])
        self.assertEqual(len(replies), 3, "a notification gets no reply")
        self.assertEqual(replies[0]["result"]["protocolVersion"], "2025-06-18")
        tools = {t["name"]: t for t in replies[1]["result"]["tools"]}
        self.assertEqual(set(tools), READ_TOOLS | TRADE_TOOLS)
        for name, tool in tools.items():
            self.assertEqual(tool["annotations"]["readOnlyHint"], name not in TRADE_TOOLS, name)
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
        cases = [({}, False), ({"MT5_AUTONOMOUS_RUN": "1"}, False), ({"MT5_AUTONOMOUS_MODE": "true"}, False),
                 ({"MT5_AUTONOMOUS_MODE": "true", "MT5_AUTONOMOUS_RUN": "1"}, True)]
        for env, expected in cases:
            data, _ = call("trading_settings", settings=env)
            self.assertEqual(data["autonomous_run"], expected, env)

    def test_strategy_text_or_file(self):
        data, _ = call("trading_settings")
        self.assertIsNone(data["strategy_text"])
        self.assertEqual(data["strategy"], "not set")
        data, _ = call("trading_settings", settings={"MT5_STRATEGY": "Buy EURUSD when H1 closes above the 50 EMA."})
        self.assertEqual(data["strategy_text"], "Buy EURUSD when H1 closes above the 50 EMA.")
        with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False) as f:
            f.write("Rules from a file\n")
        try:
            data, _ = call("trading_settings", settings={"MT5_STRATEGY": f.name})
            self.assertEqual(data["strategy_text"], "Rules from a file")
        finally:
            os.unlink(f.name)
        text, err = call("trading_settings", settings={"MT5_STRATEGY": "/no/such/strategy.md"})
        self.assertTrue(text.startswith("STRATEGY_UNREADABLE"), text)

    def test_new_settings_defaults(self):
        data, _ = call("trading_settings")
        self.assertEqual((data["max_daily_loss_percent"], data["max_open_positions"], data["check_interval_minutes"]), ("5", 5, 15))
        self.assertFalse(data["autonomous_mode"])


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
        for env in ({"MT5_AUTONOMOUS_RUN": "1"}, {"CLAUDE_PLUGIN_OPTION_AUTONOMOUS_MODE": "true"},
                    {"CLAUDE_PLUGIN_OPTION_AUTONOMOUS_MODE": "false", "MT5_AUTONOMOUS_RUN": "1"}):
            self.assertEqual(hook(event, env)["permissionDecision"], "ask", env)
        decision = hook(event, {"CLAUDE_PLUGIN_OPTION_AUTONOMOUS_MODE": "true", "MT5_AUTONOMOUS_RUN": "1"})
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


class Mt5Command(unittest.TestCase):
    """The short "mt5" command and its launcher in ~/.local/bin, with a throwaway HOME."""

    def setUp(self):
        self.home = tempfile.TemporaryDirectory()
        self.env = {"HOME": self.home.name, "PATH": os.environ["PATH"]}

    def tearDown(self):
        self.home.cleanup()

    def run_cli(self, *args, program=None):
        return subprocess.run([str(program or MT5_CLI), *args], capture_output=True, text=True, env=self.env, timeout=30)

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

    def test_launcher_follows_an_update(self):
        self.run_cli("link")
        launcher = Path(self.home.name, ".local/bin/mt5")
        # Claude Code moved the plugin to a new version folder: the recorded one is gone.
        Path(self.home.name, ".mt5-autotrade/plugin-root").write_text("/gone/0.3.0\n")
        moved = Path(self.home.name, ".claude/plugins/cache/mt5-local/mt5/0.3.1")
        (moved / "scripts").mkdir(parents=True)
        (moved / "scripts/mt5").write_text("#!/usr/bin/env bash\necho moved-$1\n")
        (moved / "scripts/mt5").chmod(0o755)
        self.assertEqual(self.run_cli("where", program=launcher).stdout.strip(), "moved-where")

    def test_quiet_link_only_records(self):
        self.run_cli("link", "--quiet")
        self.assertTrue(Path(self.home.name, ".mt5-autotrade/plugin-root").exists())
        self.assertFalse(Path(self.home.name, ".local/bin/mt5").exists())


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


if __name__ == "__main__":
    unittest.main()
