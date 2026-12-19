"""Stands in for MetaEditor64.exe and the tester's terminal64.exe in tests (MT5_ROBOT_EXEC).

    mt5_exec.py MetaEditor64.exe /compile:<source> /log:<log>
        an error for each line containing "oops", else a .ex5; the log in UTF-16 like MetaEditor's
    mt5_exec.py terminal64.exe /portable /config:<ini>
        a journal, a report (UTF-16 HTML) as the tester writes it, and an agent log with one guard
        refusal; with FAKE_TESTER=nologin, only the journal of a copy that has no account and stops;
        with FAKE_TESTER=noticks, a report of 0 bars
"""
import os
import sys
import time


def journal(folder, *lines):
    os.makedirs(os.path.join(folder, "logs"), exist_ok=True)
    with open(os.path.join(folder, "logs", time.strftime("%Y%m%d") + ".log"), "ab") as f:
        f.write("".join(f"AB\t0\t10:00:00.000\t{source}\t{message}\r\n" for source, message in lines).encode("utf-16-le"))


exe, args = sys.argv[1], sys.argv[2:]
opts = {a.split(":", 1)[0]: a.split(":", 1)[1] for a in args if ":" in a}

if exe == "MetaEditor64.exe":
    source, log = opts["/compile"], opts["/log"]
    lines = open(source, encoding="utf-8").read().splitlines()
    name = os.path.basename(source)
    errors = [f"{name}({i},12) : error 154: 'oops' - semicolon expected" for i, line in enumerate(lines, 1) if "oops" in line]
    out = errors + [f"Result: {len(errors)} errors, 0 warnings, 10 ms elapsed"]
    with open(log, "w", encoding="utf-16") as f:
        f.write("\r\n".join(out) + "\r\n")
    if not errors:
        open(source[:-4] + ".ex5", "wb").write(b"EX5")
    sys.exit(len(errors) == 0)

if exe == "terminal64.exe":
    ini = opts["/config"]
    folder = os.path.dirname(ini)
    settings = dict(line.strip().split("=", 1) for line in open(ini) if "=" in line)
    with open(os.path.join(folder, "args.txt"), "w") as f:
        f.write(open(ini).read())
    journal(folder, ("Terminal", "MetaTrader 5 x64 build 6411 started for MetaQuotes Ltd."),
            ("MCP", "bind error on 127.0.0.1:22346 [ (10048)]"))
    if os.environ.get("FAKE_TESTER") == "nologin":
        journal(folder, ("Terminal", "exit with code 0"), ("Terminal", "shutdown with 10053"))
        sys.exit(0)
    journal(folder, ("Network", "'5012345': authorized on Broker-Demo"), ("Tester", "automatic testing started"),
            ("Tester", 'last test passed with result "successfully finished" in 0:00:01.500'))
    rows = {
        "Expert": settings["Expert"], "Symbol": settings["Symbol"], "Initial Deposit": "500.00",
        "History Quality": "100%", "Bars": "3 143", "Total Net Profit": "-28.91", "Gross Profit": "39.45",
        "Gross Loss": "-68.36", "Profit Factor": "0.58", "Expected Payoff": "-0.51",
        "Balance Drawdown Maximal": "40.44 (8.01%)", "Equity Drawdown Relative": "8.72% (43.80)",
        "Recovery Factor": "-0.65", "Sharpe Ratio": "-5.00", "Total Trades": "57",
        "Profit Trades (% of total)": "12 (21.05%)", "Long Trades (won %)": "28 (10.71%)",
    }
    if os.environ.get("FAKE_TESTER") == "noticks":  # like MT5: nothing tested, and a report all the same
        rows.update({"Bars": "0", "Total Trades": "0", "History Quality": "n/a"})
        journal(os.path.join(folder, "Tester"), ("Tester", "EURUSD: preliminary downloading of history ticks canceled"),
                ("Tester", "no history data, stop testing"))
    page = "<html><body><table>" + "".join(f"<tr><td nowrap>{k}:</td>\r\n<td nowrap><b>{v}</b></td></tr>" for k, v in rows.items()) + "</table></body></html>"
    with open(os.path.join(folder, settings["Report"] + ".htm"), "w", encoding="utf-16") as f:
        f.write(page)
    logs = os.path.join(folder, "Tester", "Agent-127.0.0.1-3000", "logs")
    os.makedirs(logs, exist_ok=True)
    log = os.path.join(logs, "20261211.log")  # like MT5's: one file a day, each run added to it
    with open(log, "ab") as f:
        f.write("".join(line + "\r\n" for line in (
            "CS\t0\t10:00:00.000\tHistory\t" + settings["Symbol"] + ": history synchronized from " + os.environ.get("FAKE_M1_FROM", "2018.01.01") + " to 2026.12.01",
            "CS\t0\t10:00:00.000\tTest\t2026.09.03 09:00:00   ClaudeMT5 REFUSED VOLUME_LIMIT: 0.50 lots is over max_volume 0.10")).encode("utf-16-le"))
    sys.exit(0)

sys.exit(f"unknown program {exe}")
