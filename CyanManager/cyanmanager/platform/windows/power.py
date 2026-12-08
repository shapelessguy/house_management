"""Start&Shutdown's part on Windows: the pointer (GetCursorPos), the screens' power (every one:
SC_MONITORPOWER, standby that any input wakes; some: the old CyanManager's MultiMonitorTool
/TurnOff and /TurnOn, by their device names), shutdown.exe's countdown, and the session's end (a hidden window of ours
answering WM_QUERYENDSESSION: Windows waits for it, a few seconds at most).
"""
from __future__ import annotations

import ctypes
import logging
import subprocess
import threading
from ctypes import wintypes as W
from pathlib import Path
from typing import Callable

from . import win32
from .input import MOUSEEVENTF_MOVE, _mouse, _send

log = logging.getLogger(__name__)
HWND_BROADCAST = W.HWND(0xFFFF)
WM_SYSCOMMAND, SC_MONITORPOWER = 0x0112, 0xF170
WM_QUERYENDSESSION, WM_ENDSESSION, WM_DESTROY = 0x0011, 0x0016, 0x0002
LRESULT = ctypes.c_ssize_t
DESKTOP_SWITCHDESKTOP, UOI_NAME = 0x0100, 2
OpenInputDesktop = win32._proto(win32.user32, "OpenInputDesktop", W.HANDLE, W.DWORD, W.BOOL, W.DWORD)
CloseDesktop = win32._proto(win32.user32, "CloseDesktop", W.BOOL, W.HANDLE)
GetUserObjectInformationW = win32._proto(win32.user32, "GetUserObjectInformationW", W.BOOL, W.HANDLE, ctypes.c_int,
                                         ctypes.c_void_p, W.DWORD, ctypes.POINTER(W.DWORD))
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, W.HWND, W.UINT, W.WPARAM, W.LPARAM)


class WNDCLASSW(ctypes.Structure):
    _fields_ = [("style", W.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int), ("hInstance", W.HINSTANCE), ("hIcon", W.HICON),
                ("hCursor", W.HANDLE), ("hbrBackground", W.HBRUSH), ("lpszMenuName", W.LPCWSTR),
                ("lpszClassName", W.LPCWSTR)]


u = win32.user32
GetCursorPos = win32._proto(u, "GetCursorPos", W.BOOL, ctypes.POINTER(win32.POINT))
PostMessageW = win32._proto(u, "PostMessageW", W.BOOL, W.HWND, W.UINT, W.WPARAM, W.LPARAM)
DefWindowProcW = win32._proto(u, "DefWindowProcW", LRESULT, W.HWND, W.UINT, W.WPARAM, W.LPARAM)
RegisterClassW = win32._proto(u, "RegisterClassW", W.ATOM, ctypes.POINTER(WNDCLASSW))
CreateWindowExW = win32._proto(u, "CreateWindowExW", W.HWND, W.DWORD, W.LPCWSTR, W.LPCWSTR, W.DWORD, ctypes.c_int,
                               ctypes.c_int, ctypes.c_int, ctypes.c_int, W.HWND, W.HMENU, W.HINSTANCE, W.LPVOID)
DestroyWindow = win32._proto(u, "DestroyWindow", W.BOOL, W.HWND)
TranslateMessage = win32._proto(u, "TranslateMessage", W.BOOL, ctypes.POINTER(win32.MSG))
DispatchMessageW = win32._proto(u, "DispatchMessageW", LRESULT, ctypes.POINTER(win32.MSG))
GetModuleHandleW = win32._proto(win32.kernel32, "GetModuleHandleW", W.HMODULE, W.LPCWSTR)
_NO_WINDOW = subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0

# The window class is registered once per process and keeps the procedure it was given, so that
# procedure lives as long as the process: a new one at each watch would leave the class calling a
# freed one (the crash on a profile switch, which restarts Start&Shutdown). It finds the
# callbacks of its thread here, a window's messages coming on the thread that made it.
_handlers: dict[int, tuple[Callable[[], None], Callable[[], None]]] = {}   # thread id: (ending, cancelled)


def _session_proc(hwnd, msg, wparam, lparam):
    h = _handlers.get(win32.GetCurrentThreadId())
    if h is not None and msg == WM_QUERYENDSESSION:
        try:
            h[0]()
        except Exception:
            log.exception("session end")
        return 1
    if h is not None and msg == WM_ENDSESSION and not wparam:
        try:
            h[1]()
        except Exception:
            log.exception("session end called off")
        return 0
    return DefWindowProcW(hwnd, msg, wparam, lparam)


_SESSION_PROC = WNDPROC(_session_proc)
_class_lock = threading.Lock()
_class_registered = False


def _register_class(hinst) -> None:
    global _class_registered
    with _class_lock:
        if not _class_registered:
            cls = WNDCLASSW(lpfnWndProc=_SESSION_PROC, hInstance=hinst, lpszClassName="CyanManagerSession")
            RegisterClassW(ctypes.byref(cls))
            _class_registered = True


class WindowsPower:
    def __init__(self, multimonitor: Path):
        self.multimonitor = multimonitor          # MultiMonitorTool.exe
        self._thread: threading.Thread | None = None
        self._thread_id = 0

    def cursor(self) -> tuple[int, int] | None:
        pt = win32.POINT()
        return (pt.x, pt.y) if GetCursorPos(ctypes.byref(pt)) else None

    def session_locked(self) -> bool | None:
        # locked: the input desktop is Winlogon's (or not ours to open), not "Default"
        desk = OpenInputDesktop(0, False, DESKTOP_SWITCHDESKTOP)
        if not desk:
            return True
        try:
            name = ctypes.create_unicode_buffer(64)
            if not GetUserObjectInformationW(desk, UOI_NAME, name, ctypes.sizeof(name), None):
                return None
            return name.value.casefold() != "default"
        finally:
            CloseDesktop(desk)

    def monitors_on(self) -> bool | None:
        return None                     # Windows does not say

    def monitors(self, on: bool, screens: list[dict] | None = None) -> None:
        # every screen: Windows' standby (SC_MONITORPOWER); some: those only, by MultiMonitorTool
        if screens is not None:
            if not self.multimonitor.is_file():
                raise FileNotFoundError(f"no MultiMonitorTool at {self.multimonitor}: it turns single screens on and off")
            if screens:
                subprocess.run([str(self.multimonitor), "/TurnOn" if on else "/TurnOff",
                                *(s["connector"] for s in screens)], creationflags=_NO_WINDOW, check=False)
            return
        if on:
            _send([_mouse(MOUSEEVENTF_MOVE, 1, 0), _mouse(MOUSEEVENTF_MOVE, -1, 0)])   # input wakes them
            PostMessageW(HWND_BROADCAST, WM_SYSCOMMAND, SC_MONITORPOWER, -1)
        else:
            PostMessageW(HWND_BROADCAST, WM_SYSCOMMAND, SC_MONITORPOWER, 2)

    def schedule_shutdown(self, seconds: int) -> None:
        subprocess.run(["shutdown", "/s", "/t", str(int(seconds))], creationflags=_NO_WINDOW, check=False)

    def cancel_shutdown(self) -> None:
        subprocess.run(["shutdown", "/a"], creationflags=_NO_WINDOW, check=False)

    # ------------------------------------------------------------ the session's end

    def watch_session_end(self, ending: Callable[[], None], cancelled: Callable[[], None]) -> None:
        self.unwatch_session_end()
        ready = threading.Event()
        self._thread = threading.Thread(target=self._pump, args=(ending, cancelled, ready),
                                        name="session end", daemon=True)
        self._thread.start()
        ready.wait(5)

    def unwatch_session_end(self) -> None:
        t, self._thread = self._thread, None
        if t is not None and self._thread_id:
            win32.PostThreadMessageW(self._thread_id, win32.WM_QUIT, 0, 0)
            t.join(5)

    def _pump(self, ending, cancelled, ready: threading.Event) -> None:
        tid = self._thread_id = win32.GetCurrentThreadId()
        _handlers[tid] = (ending, cancelled)
        hwnd = None
        try:
            hinst = GetModuleHandleW(None)
            _register_class(hinst)
            # a top-level window (hidden): a message-only one is not told of the session's end
            hwnd = CreateWindowExW(0, "CyanManagerSession", "CyanManager session", 0, 0, 0, 0, 0,
                                   None, None, hinst, None)
            ready.set()
            msg = win32.MSG()
            while win32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                TranslateMessage(ctypes.byref(msg))
                DispatchMessageW(ctypes.byref(msg))
        finally:
            if hwnd:
                DestroyWindow(hwnd)
            _handlers.pop(tid, None)
