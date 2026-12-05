"""The Timer on Windows: the old CyanManager's own Timer.exe, shipped in tools/Timer (it needs
the .NET 10 Desktop Runtime). When one ends it
writes HKCU\\CyanHotkey "alarm" = "ALARM", which KeyboardHotkeys read back for CyanManager:
here it is read and deleted by us (Timer.exe deletes it itself after 1.5 s if nobody did).
Timer.exe opens in the middle of the screen: it is moved right below the pointer as soon as
its window is there (as the timer on KDE)."""
from __future__ import annotations

import ctypes
import ctypes.wintypes as W
import logging
import subprocess
import threading
import time
import winreg
from pathlib import Path
from typing import Callable

from ..common.timer import GAP
from . import win32

log = logging.getLogger(__name__)
KEY, VALUE = "CyanHotkey", "alarm"
GetCursorPos = win32._proto(win32.user32, "GetCursorPos", W.BOOL, ctypes.POINTER(win32.POINT))
MonitorFromPoint = win32._proto(win32.user32, "MonitorFromPoint", W.HMONITOR, win32.POINT, W.DWORD)
SWP_NOSIZE, SWP_NOZORDER, SWP_NOACTIVATE = 0x0001, 0x0004, 0x0010
MONITOR_DEFAULTTONEAREST = 2


def _window_of(pid: int) -> int | None:
    """The visible top-level window of this process, if it has one yet."""
    found: list[int] = []

    def each(hwnd, _):
        if win32.IsWindowVisible(hwnd) and win32.window_pid(hwnd) == pid:
            found.append(hwnd)
            return False
        return True
    win32.EnumWindows(win32.WNDENUMPROC(each), 0)
    return found[0] if found else None


def _below_pointer(hwnd: int) -> None:
    """Centred right below the pointer, kept in its screen's work area."""
    c, r, info = win32.POINT(), win32.RECT(), win32.MONITORINFOEXW()
    GetCursorPos(ctypes.byref(c))
    win32.GetWindowRect(hwnd, ctypes.byref(r))
    info.cbSize = ctypes.sizeof(info)
    win32.GetMonitorInfoW(MonitorFromPoint(c, MONITOR_DEFAULTTONEAREST), ctypes.byref(info))
    a, w, h = info.rcWork, r.right - r.left, r.bottom - r.top
    x = max(a.left, min(c.x - w // 2, a.right - w))
    y = max(a.top, min(c.y + GAP, a.bottom - h))
    win32.SetWindowPos(hwnd, None, x, y, 0, 0, SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE)


class WindowsTimer:
    def __init__(self, exe: Path):
        self.exe = exe
        self._ring: Callable[[], None] | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self, ring: Callable[[], None]) -> None:
        if not self.exe.is_file():
            raise FileNotFoundError(f"no Timer.exe at {self.exe}")
        self._ring = ring
        self._stop.clear()
        self._thread = threading.Thread(target=self._watch, name="timer", daemon=True)
        self._thread.start()

    def _watch(self) -> None:
        while not self._stop.wait(0.2):
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, KEY, 0, winreg.KEY_READ | winreg.KEY_SET_VALUE) as k:
                    value, _ = winreg.QueryValueEx(k, VALUE)
                    winreg.DeleteValue(k, VALUE)
            except OSError:
                continue                 # no key, or no alarm in it
            if value == "ALARM" and self._ring is not None:
                try:
                    self._ring()
                except Exception:
                    log.exception("the timer's ring failed")

    def show(self) -> None:
        p = subprocess.Popen([str(self.exe)], cwd=str(self.exe.parent))
        threading.Thread(target=self._place, args=(p.pid,), name="timer place", daemon=True).start()

    @staticmethod
    def _place(pid: int) -> None:
        end = time.monotonic() + 5            # a .NET program: a moment to start
        while time.monotonic() < end:
            hwnd = _window_of(pid)
            if hwnd:
                _below_pointer(hwnd)
                return
            time.sleep(0.01)
        log.warning("Timer.exe showed no window: it stays where it opened")

    def stop(self) -> None:
        self._stop.set()
