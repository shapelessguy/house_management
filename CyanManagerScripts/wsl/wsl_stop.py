"""Stop WSL so that it stays stopped. CyanManager's "WSL Ubuntu" stops with this.

    pythonw wsl_stop.py             close VS Code's WSL windows, then stop WSL
    python wsl_stop.py --list       only say what uses WSL now: nothing is closed

`wsl --shutdown` alone does stop WSL, but whatever still wants it starts it again: a VS Code window
opened in WSL reconnects by itself. So those windows are closed first, as their X does: VS Code
asks about unsaved files if it has to, and WSL is left running if the window then stays open.
Other VS Code windows are not touched. If WSL comes back it is stopped again, STOP_TRIES times in
all; if it is still there, a message says what uses it.
"""
from __future__ import annotations

import ctypes
import subprocess
import sys
import time
from ctypes import wintypes

import psutil

WSL = r"C:\Windows\System32\wsl.exe"
VM = "vmmemwsl"                          # the process of WSL's virtual machine
EDITORS = {"code.exe", "code - insiders.exe"}
WSL_TITLE = "[WSL"                       # "file - folder [WSL: Ubuntu-24.04] - Visual Studio Code"
HELPER = "wsldaemon.js"                  # VS Code's process that keeps the connection to WSL
CLOSE_SECONDS = 60                       # time to answer VS Code about unsaved files
STOP_TRIES = 3
STAYS_DOWN = 6                           # seconds without WSL that count as stopped
WM_CLOSE = 0x0010


def _name(p: psutil.Process) -> str:
    try:
        return p.name()
    except psutil.Error:
        return ""


def editor_windows() -> list[tuple[int, str]]:
    """(handle, title) of the VS Code windows opened in WSL."""
    user32 = ctypes.WinDLL("user32")
    found: list[tuple[int, str]] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(hwnd, _):
        if user32.IsWindowVisible(hwnd):
            title = ctypes.create_unicode_buffer(512)
            user32.GetWindowTextW(hwnd, title, 512)
            if WSL_TITLE in title.value:
                pid = wintypes.DWORD()
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                if psutil.pid_exists(pid.value) and _name(psutil.Process(pid.value)).lower() in EDITORS:
                    found.append((hwnd, title.value))
        return True

    user32.EnumWindows(each, 0)
    return found


def close_window(hwnd: int) -> None:
    ctypes.WinDLL("user32").PostMessageW(wintypes.HWND(hwnd), WM_CLOSE, 0, 0)


def helpers() -> list[psutil.Process]:
    """VS Code's WSL helpers: they can outlive the window they were started for."""
    out = []
    for p in psutil.process_iter(["name", "cmdline"]):
        if (p.info["name"] or "").lower() in EDITORS and any(
                a.lower().endswith(HELPER) for a in p.info["cmdline"] or []):
            out.append(p)
    return out


def users() -> list[str]:
    """The programs that run something in WSL now: who started each wsl.exe."""
    names = set()
    for p in psutil.process_iter(["name"]):
        if (p.info["name"] or "").lower() != "wsl.exe":
            continue
        try:
            parent = p.parent()
        except psutil.Error:
            continue
        name = _name(parent) if parent else ""
        if name.lower() != "wsl.exe":                # wsl.exe starts a second one of itself
            names.add(name or "a program that has ended")
    return sorted(names, key=str.lower)


def running() -> bool:
    return any((p.info["name"] or "").lower() == VM for p in psutil.process_iter(["name"]))


def shutdown() -> None:
    try:
        subprocess.run([WSL, "--shutdown"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW, timeout=30)
    except subprocess.TimeoutExpired:
        pass


def close_editors() -> bool:
    """False if a window stayed open (its question about unsaved files answered with Cancel)."""
    asked: set[int] = set()
    until = time.monotonic() + CLOSE_SECONDS
    while windows := editor_windows():
        if time.monotonic() > until:
            return False
        for hwnd, _ in windows:
            if hwnd not in asked:                    # once each: not a second question
                close_window(hwnd)
                asked.add(hwnd)
        time.sleep(0.3)
    left = helpers()
    for p in left:
        try:
            p.terminate()
        except psutil.Error:
            pass
    psutil.wait_procs(left, timeout=5)
    return True


def stop() -> str | None:
    """None once WSL is down and stays down, else why it is not."""
    if not running():
        return None
    if not close_editors():
        return "A VS Code window opened in WSL is still open, so WSL was left running."
    back: list[str] = []
    for _ in range(STOP_TRIES):
        shutdown()
        until = time.monotonic() + STAYS_DOWN
        while time.monotonic() < until:
            time.sleep(0.3)
            if running():
                back = users() or back
                if time.monotonic() > until - STAYS_DOWN + 2:     # not just its last moments
                    break
        else:
            return None
    return "WSL starts again each time it is stopped. Using it: " + (", ".join(back) or "unknown") + "."


def main() -> int:
    if "--list" in sys.argv[1:]:
        print("WSL is", "running" if running() else "stopped")
        print("would close:", [t for _, t in editor_windows()] or "no window")
        print("VS Code helpers:", [p.pid for p in helpers()])
        print("used by:", ", ".join(users()) or "nothing")
        return 0
    why = stop()
    if why:
        ctypes.WinDLL("user32").MessageBoxW(None, why, "WSL not stopped", 0x30 | 0x40000)   # warning, on top
    return 1 if why else 0


if __name__ == "__main__":
    sys.exit(main())
