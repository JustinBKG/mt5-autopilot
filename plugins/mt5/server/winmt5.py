"""MT5 on Windows itself (no Wine): where it is, whether it runs, starting and closing it.

Used by the plugin's server and by its Windows scripts. Standard library only.
"""
import ctypes
import glob
import os
import subprocess
import time
from ctypes import wintypes

HOME = os.path.join(os.environ.get("LOCALAPPDATA", ""), "mt5-autopilot")  # the plugin's own folder (install-windows.ps1)
CHOSEN = os.path.join(HOME, "terminal")  # the MT5 chosen at "mt5 login", when there are several
START_INI = "claude-start.ini"
NO_WINDOW = 0x08000000


def same(a, b):
    return os.path.normcase(os.path.normpath(a)) == os.path.normcase(os.path.normpath(b))


class _Entry(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("usage", wintypes.DWORD), ("pid", wintypes.DWORD), ("heap", ctypes.c_size_t),
                ("module", wintypes.DWORD), ("threads", wintypes.DWORD), ("parent", wintypes.DWORD), ("priority", wintypes.LONG),
                ("flags", wintypes.DWORD), ("name", wintypes.WCHAR * 260)]


def processes():
    """[(pid, parent's pid, full path or name), ...]"""
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    k.OpenProcess.restype = wintypes.HANDLE
    k.Process32FirstW.argtypes = k.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_Entry)]
    k.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    out, snap, entry = [], k.CreateToolhelp32Snapshot(2, 0), _Entry()
    entry.size = ctypes.sizeof(_Entry)
    more = k.Process32FirstW(snap, ctypes.byref(entry))
    while more:
        path = entry.name
        handle = k.OpenProcess(0x1000, False, entry.pid)
        if handle:
            text, size = ctypes.create_unicode_buffer(1024), wintypes.DWORD(1024)
            if k.QueryFullProcessImageNameW(handle, 0, text, ctypes.byref(size)):
                path = text.value
            k.CloseHandle(handle)
        out.append((entry.pid, entry.parent, path))
        more = k.Process32NextW(snap, ctypes.byref(entry))
    k.CloseHandle(snap)
    return out


def _is_terminal(path):
    return os.path.basename(path).lower() == "terminal64.exe" and not os.path.dirname(path).endswith(" Tester")


def installed():
    """Every MT5 on this computer (each broker has its own): paths of terminal64.exe."""
    import winreg
    folders = []
    for root, key in [(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
                      (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
                      (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall")]:
        try:
            with winreg.OpenKey(root, key) as parent:
                for i in range(winreg.QueryInfoKey(parent)[0]):
                    try:
                        with winreg.OpenKey(parent, winreg.EnumKey(parent, i)) as item:
                            folders.append(str(winreg.QueryValueEx(item, "InstallLocation")[0]).strip('"'))
                    except OSError:
                        continue
        except OSError:
            continue
    folders += glob.glob(os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "*"))
    out = []
    for folder in folders:
        exe = os.path.join(folder, "terminal64.exe")
        if folder and os.path.isfile(exe) and not any(same(exe, x) for x in out):
            out.append(exe)
    return out


def terminal():
    """The MT5 the plugin works with: MT5_TERMINAL_PATH, the one chosen at mt5 login, the one
    running, or the first installed. None when there is none."""
    chosen = ""
    if os.path.exists(CHOSEN):
        with open(CHOSEN, encoding="utf-8") as f:
            chosen = f.read().strip()
    for path in (os.environ.get("MT5_TERMINAL_PATH"), chosen):
        if path and os.path.isfile(path):
            return path
    running = [path for _, _, path in processes() if _is_terminal(path) and os.path.isfile(path)]
    return (running or installed() or [None])[0]


def choose(path):
    os.makedirs(HOME, exist_ok=True)
    with open(CHOSEN, "w", encoding="utf-8") as f:
        f.write(path)


def data_folder(exe):
    """Where this MT5 keeps its settings, logs and MQL5: not its own folder, except when portable.
    None before its first start."""
    for origin in glob.glob(os.path.join(os.environ.get("APPDATA", ""), "MetaQuotes", "Terminal", "*", "origin.txt")):
        with open(origin, "rb") as f:
            if same(f.read().decode("utf-16", "replace").strip("\ufeff\r\n\0 "), os.path.dirname(exe)):
                return os.path.dirname(origin)
    folder = os.path.dirname(exe)
    return folder if os.path.isdir(os.path.join(folder, "MQL5")) else None


def pids(exe):
    return [pid for pid, _, path in processes() if _is_terminal(path) and (same(path, exe) or path.lower() == "terminal64.exe")]


def start(exe):
    """Opens MT5 with the plugin's start settings when there are any (robots.py writes them)."""
    data = data_folder(exe)
    ini = os.path.join(data, START_INI) if data else ""
    args = [exe] + ([f"/config:{ini}"] if ini and os.path.exists(ini) else [])
    for flags in (0x01000000 | 0x00000200, 0x00000200):  # outside the caller's job, so it outlives it, when allowed
        try:
            subprocess.Popen(args, cwd=os.path.dirname(exe), creationflags=flags, close_fds=True,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return
        except PermissionError:
            continue
    raise OSError("Windows did not allow MT5 to be started")


def stop(exe):
    """Closes MT5 properly, like File > Exit, so it saves its settings; ends it only if it hangs."""
    for force in ([], ["/f"]):
        for pid in pids(exe):
            subprocess.run(["taskkill", *force, "/pid", str(pid)], capture_output=True, creationflags=NO_WINDOW)
        for _ in range(30):
            if not pids(exe):
                return
            time.sleep(1)
