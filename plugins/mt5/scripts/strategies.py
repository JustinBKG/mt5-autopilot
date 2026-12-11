"""The strategy library from the terminal (Linux python3), for the mt5 command and the runner.

    strategies.py list                 the strategies, one line each
    strategies.py show <id>            one strategy, with its rules
    strategies.py activate <id>        also: pause <id>, retire <id>
    strategies.py next [offset]        "<time> <id,id...>": the next Claude check and who is due
    strategies.py needs-offset         exit 0 if a Claude strategy's timeframe is over H1
    strategies.py active               exit 0 if a Claude strategy is active or finishing

Same rules as the plugin's server: both use server/library.py.
"""
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "server"))
import library  # noqa: E402

BASE = library.base_dir()
WORKING = ("active", "finishing")


def claude_working():
    return [m for m in library.load_all(BASE) if m["executor"] == "claude" and m["status"] in WORKING]


def line(meta):
    status = meta["status"].upper() if meta["status"] in WORKING else meta["status"]
    if meta["status"] == "finishing":
        status += f" (then {meta.get('then', 'paused')})"
    limits = ", ".join(f"{k} {v}" for k, v in meta.get("limits", {}).items()) or "account limits only"
    return f"  {meta['id']:<22} {status:<22} {meta['executor']:<7} {','.join(meta['symbols']) or '-':<20} {meta['timeframe']:<4} v{meta['version']}  ({limits})"


def main(argv):
    cmd = argv[0] if argv else "list"
    if cmd == "list":
        items = library.load_all(BASE)
        if not items:
            print("No strategies yet. In Claude Code: /mt5:strategy writes one with you.")
            return 0
        print(f"  {'ID':<22} {'STATUS':<22} {'BY':<7} {'SYMBOLS':<20} {'TF':<4} VERSION")
        for meta in items:
            print(line(meta))
        print("\nOne active strategy per symbol. FINISHING: opens nothing new, manages its open trades until they close.")
        return 0
    if cmd == "show" and len(argv) == 2:
        meta = library.get(BASE, argv[1], with_text=True)
        print(line(meta).strip())
        print(f"magic number {meta['magic']}, created {meta.get('created')}, updated {meta.get('updated')}\n")
        print(meta["text"])
        return 0
    if cmd in ("activate", "pause", "retire") and len(argv) == 2:
        status = {"activate": "active", "pause": "paused", "retire": "retired"}[cmd]
        _, note = library.set_status(BASE, argv[1], status)
        print(note)
        if status == "active":
            print("Unattended trading must also be on: /plugin -> mt5 -> configure -> unattended_trading. Check it: mt5 status")
        return 0
    if cmd == "next":
        offset = int(argv[1]) if len(argv) > 1 else 0
        at, ids = library.next_check(BASE, int(time.time()), offset)
        if at is not None:
            print(at, ",".join(ids))
        return 0
    if cmd == "needs-offset":
        return 0 if any(library.TIMEFRAME_MINUTES.get(m["timeframe"], 60) > 60 for m in claude_working()) else 1
    if cmd == "active":
        return 0 if claude_working() else 1
    print(__doc__.strip().split("\n\n")[1])
    return 2


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except library.LibraryError as err:
        print(f"{err.code}: {err.message}")
        sys.exit(1)
