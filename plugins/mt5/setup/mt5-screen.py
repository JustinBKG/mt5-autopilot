#!/usr/bin/env python3
"""Clicks and types in MT5 on the plugin's virtual screen (Xvfb), where nobody sees MT5.

    python3 mt5-screen.py find-broker <display> <server name> <MT5's Config/servers.dat>
    python3 mt5-screen.py login <display> <account number> <server>     (password on stdin)

find-broker: a new MT5 knows only MetaQuotes' own servers, and a login on another broker's server
is ignored without a word. MT5 learns a broker's servers when you search the broker in
File > Open an Account: this does that search, and succeeds when servers.dat grows.

login: fills MT5's own Login window (File > Login to Trade Account) with "Save password" ticked,
so MT5 keeps the password itself (encrypted, in its account list) and logs in again after every
restart. A password given in a start-up file (/config:) is used once and never kept. The password
is read from stdin, so it never appears in a command line or a file.

MT5 must be running on that display. Only for the virtual screen: on a desktop, the person clicks
(mt5 login says what). Standard library only; libX11 and libXtst come with Wine and Xvfb.
"""
import ctypes
import ctypes.util
import os
import sys
import time

# Where things are on the plugin's virtual screen (1280x1024, MT5 maximized), MT5 build 6411.
FILE_MENU = (22, 41)
OPEN_ACCOUNT_ITEM = (75, 344)
LOGIN_ITEM = (75, 413)
SEARCH_FIELD = (573, 360)
FIND_BUTTON = (907, 360)
# Inside the Login window (525x214), from its top-left corner.
LOGIN_FIELD = (190, 74)
PASSWORD_FIELD = (200, 102)
SERVER_FIELD = (300, 131)
SAVE_PASSWORD_BOX = (142, 156)
OK_BUTTON = (214, 195)


class XWindowAttributes(ctypes.Structure):
    _fields_ = [("x", ctypes.c_int), ("y", ctypes.c_int), ("width", ctypes.c_int), ("height", ctypes.c_int),
                ("rest", ctypes.c_char * 200)]


class Screen:
    def __init__(self, display):
        self.x = ctypes.cdll.LoadLibrary(ctypes.util.find_library("X11") or "libX11.so.6")
        self.t = ctypes.cdll.LoadLibrary(ctypes.util.find_library("Xtst") or "libXtst.so.6")
        x, t = self.x, self.t
        x.XOpenDisplay.restype = ctypes.c_void_p
        x.XDefaultRootWindow.restype = ctypes.c_ulong
        x.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
        x.XKeysymToKeycode.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        x.XKeysymToKeycode.restype = ctypes.c_ubyte
        x.XStringToKeysym.restype = ctypes.c_ulong
        x.XkbKeycodeToKeysym.argtypes = [ctypes.c_void_p, ctypes.c_ubyte, ctypes.c_int, ctypes.c_int]
        x.XkbKeycodeToKeysym.restype = ctypes.c_ulong
        x.XFlush.argtypes = [ctypes.c_void_p]
        x.XQueryTree.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong),
                                 ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.POINTER(ctypes.c_ulong)),
                                 ctypes.POINTER(ctypes.c_uint)]
        x.XFetchName.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ctypes.c_char_p)]
        x.XFree.argtypes = [ctypes.c_void_p]
        x.XGetWindowAttributes.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(XWindowAttributes)]
        x.XTranslateCoordinates.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_int, ctypes.c_int,
                                            ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int),
                                            ctypes.POINTER(ctypes.c_ulong)]
        x.XGetImage.restype = ctypes.c_void_p
        x.XGetImage.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_int, ctypes.c_uint,
                                ctypes.c_uint, ctypes.c_ulong, ctypes.c_int]
        x.XGetPixel.restype = ctypes.c_ulong
        x.XGetPixel.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int]
        t.XTestFakeMotionEvent.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_ulong]
        t.XTestFakeButtonEvent.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_int, ctypes.c_ulong]
        t.XTestFakeKeyEvent.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_int, ctypes.c_ulong]
        self.d = x.XOpenDisplay(display.encode())
        if not self.d:
            raise SystemExit(f"cannot open the screen {display}")
        self.root = x.XDefaultRootWindow(self.d)

    def windows(self):
        """{name: window id} of every named window."""
        found, todo = {}, [self.root]
        while todo:
            w = todo.pop()
            root, parent, kids, n = ctypes.c_ulong(), ctypes.c_ulong(), ctypes.POINTER(ctypes.c_ulong)(), ctypes.c_uint()
            if self.x.XQueryTree(self.d, w, ctypes.byref(root), ctypes.byref(parent), ctypes.byref(kids), ctypes.byref(n)):
                todo += [kids[i] for i in range(n.value)]
                if kids:
                    self.x.XFree(kids)
            name = ctypes.c_char_p()
            if self.x.XFetchName(self.d, w, ctypes.byref(name)) and name.value:
                found[name.value.decode("utf-8", "replace")] = w
        return found

    def origin(self, window):
        """(x, y, width, height) of a window on the screen."""
        a = XWindowAttributes()
        self.x.XGetWindowAttributes(self.d, window, ctypes.byref(a))
        rx, ry, child = ctypes.c_int(), ctypes.c_int(), ctypes.c_ulong()
        self.x.XTranslateCoordinates(self.d, window, self.root, 0, 0, ctypes.byref(rx), ctypes.byref(ry), ctypes.byref(child))
        return rx.value, ry.value, a.width, a.height

    def dark_pixels(self, x, y, size):
        img = self.x.XGetImage(self.d, self.root, x, y, size, size, 0xFFFFFFFF, 2)
        dark = 0
        for j in range(size):
            for i in range(size):
                p = self.x.XGetPixel(img, i, j)
                if ((p >> 16) & 255) + ((p >> 8) & 255) + (p & 255) < 300:
                    dark += 1
        return dark

    def click(self, pos):
        self.t.XTestFakeMotionEvent(self.d, -1, pos[0], pos[1], 0)
        self.x.XFlush(self.d)
        time.sleep(0.3)
        self.t.XTestFakeButtonEvent(self.d, 1, 1, 0)
        self.t.XTestFakeButtonEvent(self.d, 1, 0, 0)
        self.x.XFlush(self.d)
        time.sleep(0.7)

    def press(self, keysym, shift=False):
        code = self.x.XKeysymToKeycode(self.d, keysym)
        if not code:
            raise SystemExit("a character that this screen's keyboard cannot type")
        shift_code = self.x.XKeysymToKeycode(self.d, self.x.XStringToKeysym(b"Shift_L"))
        if shift:
            self.t.XTestFakeKeyEvent(self.d, shift_code, 1, 0)
        self.t.XTestFakeKeyEvent(self.d, code, 1, 0)
        self.t.XTestFakeKeyEvent(self.d, code, 0, 0)
        if shift:
            self.t.XTestFakeKeyEvent(self.d, shift_code, 0, 0)
        self.x.XFlush(self.d)
        time.sleep(0.04)

    def key(self, name, times=1):
        for _ in range(times):
            self.press(self.x.XStringToKeysym(name.encode()))

    def key_for(self, keysym):
        """(keycode, shift) of the main-keyboard key that types this keysym. The lowest keycode
        wins: some keymaps also put "(" and ")" on media keys (187, 188) that Wine ignores."""
        for code in range(8, 256):
            for level in (0, 1):
                if self.x.XkbKeycodeToKeysym(self.d, code, 0, level) == keysym:
                    return code, level == 1
        raise SystemExit("a character that this screen's keyboard cannot type")

    def type(self, text):
        shift_code = self.x.XKeysymToKeycode(self.d, self.x.XStringToKeysym(b"Shift_L"))
        for ch in text:
            # Latin-1 characters have the keysym of their code point; others 0x01000000 + code point.
            code, shift = self.key_for(ord(ch) if ord(ch) < 256 else 0x01000000 + ord(ch))
            if shift:
                self.t.XTestFakeKeyEvent(self.d, shift_code, 1, 0)
            self.t.XTestFakeKeyEvent(self.d, code, 1, 0)
            self.t.XTestFakeKeyEvent(self.d, code, 0, 0)
            if shift:
                self.t.XTestFakeKeyEvent(self.d, shift_code, 0, 0)
            self.x.XFlush(self.d)
            time.sleep(0.04)

    def wait_main_window(self):
        for _ in range(180):  # a first start on a small server is slow
            if main_window_open(self):
                time.sleep(5)
                return
            time.sleep(1)
        raise SystemExit("MT5's window did not open")

    def close_popups(self, keep=()):
        for _ in range(3):
            if not ({"Login", "Welcome to LiveUpdate"} - set(keep)) & set(self.windows()):
                return
            self.key("Escape")
            time.sleep(1)


# Endings of server names that are not part of the company's name in MT5's search.
NAME_ENDINGS = {"sc", "sv", "eu", "uk", "au", "cy", "za", "ltd", "limited", "llc", "inc", "group", "global",
                "international", "intl", "com", "net", "corp", "mt5", "mt", "server", "servers", "demo", "live",
                "real", "trial", "ecn"}


def search_terms(server):
    """What to type in MT5's broker search for a server name, best first: "ICMarketsSC-Demo" gives
    "ICMarketsSC", "IC Markets SC", "IC Markets", "ICMarkets"."""
    import re
    prefix = server.split("-")[0].strip() or server.strip()
    words = re.findall(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|\d+", prefix.replace(".", " ").replace("_", " "))
    core = list(words)
    while len(core) > 1 and core[-1].lower() in NAME_ENDINGS | {w for w in core[-1:] if w.isdigit()}:
        core.pop()
    terms = []
    for term in (prefix, " ".join(words), " ".join(core), "".join(core)):
        if len(term) >= 2 and term.lower() not in [t.lower() for t in terms]:
            terms.append(term)
    return terms


def search_once(screen, term, servers_dat):
    """One search in File > Open an Account. True when MT5 added servers (servers.dat grew)."""
    before = os.path.getsize(servers_dat) if os.path.exists(servers_dat) else 0
    screen.close_popups()
    screen.click(FILE_MENU)
    screen.click(OPEN_ACCOUNT_ITEM)
    time.sleep(4)
    screen.click(SEARCH_FIELD)
    screen.key("End")
    screen.key("BackSpace", 60)
    screen.type(term)
    screen.click(FIND_BUTTON)
    grown = False
    for _ in range(20):
        time.sleep(1)
        if os.path.exists(servers_dat) and os.path.getsize(servers_dat) > before:
            grown = True
            time.sleep(3)  # let MT5 finish writing it
            break
    screen.key("Escape")  # close the Open an Account window
    time.sleep(1)
    return grown


MT5_CLOSED = 3  # exit status: MT5 closed itself during the search (an update); start it and search again


def main_window_open(screen):
    return any(" - " in n and ("MetaTrader 5" in n or n.split(" ")[0].isdigit()) for n in screen.windows())


def find_broker(screen, server, servers_dat):
    screen.wait_main_window()
    for term in search_terms(server):
        print(f"  searching \"{term}\"...", flush=True)
        found = search_once(screen, term, servers_dat)
        if found:
            print(f"MT5 now knows the servers of \"{term}\".")
            return
        time.sleep(10)  # a new MT5 may close itself for an update during its first search
        if not main_window_open(screen):
            print("  MT5 closed itself (an update).", flush=True)
            sys.exit(MT5_CLOSED)
    raise SystemExit(f"MT5's search found no broker for {server} (tried: {', '.join(search_terms(server))})")


def replace_text(screen, pos, text):
    screen.click(pos)
    screen.key("End")
    screen.key("BackSpace", 80)
    screen.type(text)


def login(screen, account, server, password):
    screen.wait_main_window()
    screen.close_popups(keep=("Login",))
    if "Login" not in screen.windows():
        screen.click(FILE_MENU)
        screen.click(LOGIN_ITEM)
        for _ in range(20):
            if "Login" in screen.windows():
                break
            time.sleep(0.5)
        else:
            raise SystemExit("MT5's Login window did not open")
    time.sleep(1)
    gx, gy, _, _ = screen.origin(screen.windows()["Login"])
    at = lambda p: (gx + p[0], gy + p[1])  # noqa: E731
    replace_text(screen, at(LOGIN_FIELD), account)
    replace_text(screen, at(PASSWORD_FIELD), password)
    replace_text(screen, at(SERVER_FIELD), server)
    box = at(SAVE_PASSWORD_BOX)
    if screen.dark_pixels(box[0] - 3, box[1] - 3, 7) < 4:  # an empty box: tick it
        screen.click(box)
    if screen.dark_pixels(box[0] - 3, box[1] - 3, 7) < 4:
        raise SystemExit("could not tick \"Save password\" in MT5's Login window")
    screen.click(at(OK_BUTTON))
    for _ in range(20):
        if "Login" not in screen.windows():
            print("MT5's Login window filled in, with \"Save password\" ticked.")
            return
        time.sleep(0.5)
    raise SystemExit("MT5's Login window stayed open")


def main():
    if len(sys.argv) < 3 or sys.argv[1] not in ("find-broker", "login"):
        raise SystemExit(__doc__)
    if sys.argv[1] == "find-broker" and len(sys.argv) == 5:
        find_broker(Screen(sys.argv[2]), sys.argv[3], sys.argv[4])
    elif sys.argv[1] == "login" and len(sys.argv) == 5:
        password = sys.stdin.readline().rstrip("\r\n")
        if not password:
            raise SystemExit("no password on stdin")
        login(Screen(sys.argv[2]), sys.argv[3], sys.argv[4], password)
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
