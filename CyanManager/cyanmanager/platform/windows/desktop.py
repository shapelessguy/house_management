"""Screens, windows and virtual desktops on Windows 10 / 11, through Win32 (ctypes) and pyvda.

What this backend hands the core is in logical pixels (geometry.py); a window's rectangle
is what is seen of it (DWM's frame bounds), as KDE's frame geometry: the invisible resize
borders are added back when it is moved. The windows listed are the ones Alt+Tab shows.

Windows of a program running as administrator cannot be moved by one that is not
(Windows' UIPI): CyanManager moves and closes them all through the admin helper (admin.py),
which runs this same code elevated.
"""
from __future__ import annotations

import ctypes
import logging
import winreg
from dataclasses import dataclass
from typing import Sequence

import psutil

from cyanmanager.core.models import DesktopState, Display, Rect, VirtualDesktop, WindowInfo, WindowState
from ..common.displays import display_id
from . import edid, win32
from .geometry import Screen, screen_at
from .vdesktops import VirtualDesktops

log = logging.getLogger(__name__)

# Not application windows, although visible and titled
_SHELL_CLASSES = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd", "Windows.UI.Core.CoreWindow"}
_SKIP_PROCESSES = {"textinputhost.exe", "shellexperiencehost.exe", "searchhost.exe", "startmenuexperiencehost.exe"}
_FRAME_HOST = "applicationframehost.exe"   # a store app's frame: its content is another process


@dataclass
class _Monitor:
    handle: int
    display: Display
    screen: Screen


def _edid_of(device: str) -> edid.Edid | None:
    """The EDID of the monitor on an adapter output (\\\\.\\DISPLAY1), from the registry."""
    dd = win32.DISPLAY_DEVICEW()
    dd.cb = ctypes.sizeof(dd)
    if not win32.EnumDisplayDevicesW(device, 0, ctypes.byref(dd), win32.EDD_GET_DEVICE_INTERFACE_NAME):
        return None
    # \\?\DISPLAY#HKC2401#5&1a2b3c&0&UID4352#{e6f07b5f-...}
    parts = dd.DeviceID.split("#")
    if len(parts) < 3:
        return None
    key = rf"SYSTEM\CurrentControlSet\Enum\DISPLAY\{parts[1]}\{parts[2]}\Device Parameters"
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key) as k:
            data, _ = winreg.QueryValueEx(k, "EDID")
        return edid.parse(bytes(data))
    except OSError:
        return None


def _dpi_scale(hmon) -> float:
    if win32.shcore is None:
        return 1.0
    x, y = ctypes.c_uint(), ctypes.c_uint()
    if win32.shcore.GetDpiForMonitor(hmon, win32.MDT_EFFECTIVE_DPI, ctypes.byref(x), ctypes.byref(y)) != 0:
        return 1.0
    return (x.value or 96) / 96


class WinDesktop:
    def __init__(self):
        win32.set_dpi_aware()
        self.vd = VirtualDesktops()
        self._names: dict[int, str] = {}    # pid -> process name (lower case), for the frame host

    # ------------------------------------------------------------ screens

    def _monitors(self) -> list[_Monitor]:
        handles: list[int] = []

        def found(hmon, _hdc, _rect, _lp):
            handles.append(hmon)
            return True
        win32.EnumDisplayMonitors(None, None, win32.MONITORENUMPROC(found), 0)
        out = []
        for h in handles:
            mi = win32.MONITORINFOEXW()
            mi.cbSize = ctypes.sizeof(mi)
            if not win32.GetMonitorInfoW(h, ctypes.byref(mi)):
                continue
            screen = Screen(Rect(*win32.rect_of(mi.rcMonitor)), _dpi_scale(h))
            e = _edid_of(mi.szDevice)
            work = screen.to_logical(Rect(*win32.rect_of(mi.rcWork)))
            d = Display(
                id=display_id(e.manufacturer, e.model, e.serial, mi.szDevice) if e else display_id("", "", "", mi.szDevice),
                connector=mi.szDevice,
                name=" ".join(p for p in ((e.manufacturer, e.model) if e else ()) if p) or mi.szDevice,
                rect=screen.logical, scale=screen.scale, primary=bool(mi.dwFlags & win32.MONITORINFOF_PRIMARY),
                work_area=work)
            out.append(_Monitor(h, d, screen))
        return out

    def displays(self) -> list[Display]:
        return [m.display for m in self._monitors()]

    # ------------------------------------------------------------ windows

    def _process_name(self, pid: int) -> str:
        if pid not in self._names:
            try:
                self._names[pid] = psutil.Process(pid).name().lower()
            except psutil.Error:
                return ""
        return self._names[pid]

    def _content_pid(self, hwnd, pid: int) -> int:
        """A store app's window belongs to ApplicationFrameHost: its content, to the app."""
        if self._process_name(pid) != _FRAME_HOST:
            return pid
        found = []

        def child(h, _lp):
            p = win32.window_pid(h)
            if p != pid:
                found.append(p)
                return False
            return True
        win32.EnumChildWindows(hwnd, win32.WNDENUMPROC(child), 0)
        return found[0] if found else pid

    def _listed(self, hwnd) -> bool:
        """As Alt+Tab: visible, titled, not a tool window, owned only if it asks for the taskbar."""
        if not win32.IsWindowVisible(hwnd) or not win32.GetWindowTextLengthW(hwnd):
            return False
        ex = win32.GetWindowLongPtrW(hwnd, win32.GWL_EXSTYLE)
        if ex & win32.WS_EX_TOOLWINDOW:
            return False
        if win32.GetWindow(hwnd, win32.GW_OWNER) and not ex & win32.WS_EX_APPWINDOW:
            return False
        if ex & win32.WS_EX_NOACTIVATE and not ex & win32.WS_EX_APPWINDOW:
            return False
        return win32.class_name(hwnd) not in _SHELL_CLASSES

    def _window(self, hwnd: int, by_handle: dict[int, _Monitor], monitors: list[_Monitor],
                current: str, foreground: int) -> WindowInfo | None:
        pid = win32.window_pid(hwnd)
        if self._process_name(pid) in _SKIP_PROCESSES:
            return None
        cloak = win32.cloaked(hwnd)
        desktops = self.vd.of_window(hwnd, current)
        if cloak and not (cloak == win32.DWM_CLOAKED_SHELL and desktops and current not in desktops):
            return None        # hidden, and not because it is on another desktop: a suspended store app...
        mon = by_handle.get(win32.MonitorFromWindow(hwnd, win32.MONITOR_DEFAULTTONEAREST)) or (monitors[0] if monitors else None)
        iconic = bool(win32.IsIconic(hwnd))
        if iconic:
            wp = win32.WINDOWPLACEMENT()
            wp.length = ctypes.sizeof(wp)
            win32.GetWindowPlacement(hwnd, ctypes.byref(wp))
            x, y, w, h = win32.rect_of(wp.rcNormalPosition)
            prim = next((m for m in monitors if m.display.primary), mon)
            if prim is not None:        # workspace coordinates: from the primary screen's work area
                mi = win32.MONITORINFOEXW()
                mi.cbSize = ctypes.sizeof(mi)
                win32.GetMonitorInfoW(prim.handle, ctypes.byref(mi))
                x += mi.rcWork.left - mi.rcMonitor.left
                y += mi.rcWork.top - mi.rcMonitor.top
            phys = Rect(x, y, w, h)
            mon = next((m for m in monitors if m.screen.physical.contains(*phys.center)), mon)
        else:
            fb = win32.frame_bounds(hwnd)
            if fb is None:
                fb = win32.RECT()
                win32.GetWindowRect(hwnd, ctypes.byref(fb))
            phys = Rect(*win32.rect_of(fb))
        if phys.empty:
            return None
        style = win32.GetWindowLongPtrW(hwnd, win32.GWL_STYLE)
        ex = win32.GetWindowLongPtrW(hwnd, win32.GWL_EXSTYLE)
        if iconic:
            state = WindowState.MINIMIZED
        elif win32.IsZoomed(hwnd):
            state = WindowState.MAXIMIZED
        elif mon is not None and not style & win32.WS_CAPTION and phys == mon.screen.physical:
            state = WindowState.FULLSCREEN
        else:
            state = WindowState.NORMAL
        pid = self._content_pid(hwnd, pid)
        app_id = (win32.app_user_model_id(hwnd) or win32.process_app_user_model_id(pid)
                  or self._process_name(pid))
        return WindowInfo(
            id=str(hwnd), title=win32.window_text(hwnd), app_id=app_id, pid=pid,
            rect=mon.screen.to_logical(phys) if mon else phys,
            connector=mon.display.connector if mon else None, state=state, in_taskbar=True,
            active=hwnd == foreground, desktop_ids=desktops, on_top=bool(ex & win32.WS_EX_TOPMOST))

    def snapshot(self) -> DesktopState:
        self._names = {}
        monitors = self._monitors()
        by_handle = {m.handle: m for m in monitors}
        desktops, current = self.vd.list()
        foreground = win32.GetForegroundWindow() or 0
        handles: list[int] = []

        def found(hwnd, _lp):
            if self._listed(hwnd):
                handles.append(hwnd)
            return True
        win32.EnumWindows(win32.WNDENUMPROC(found), 0)
        windows = []
        for h in handles:
            try:
                w = self._window(h, by_handle, monitors, current, foreground)
            except Exception:             # closed while being read
                continue
            if w is not None:
                windows.append(w)
        return DesktopState(tuple(m.display for m in monitors), tuple(windows), tuple(desktops), current)

    def windows(self) -> list[WindowInfo]:
        return list(self.snapshot().windows)

    # ------------------------------------------------------------ changing them

    def set_window(self, window_id: str, rect: Rect | None, state: WindowState | None,
                   activate: bool = False, desktop_ids: Sequence[str] | None = None,
                   on_top: bool | None = None) -> None:
        hwnd = int(window_id)
        if not win32.IsWindow(hwnd):
            raise KeyError(f"no window {window_id}")
        # out of minimized / maximized first: a rectangle applies to a normal window. One
        # minimized from maximized comes back maximized: asked again after the first restore
        restore = win32.SW_RESTORE if activate else win32.SW_SHOWNOACTIVATE
        if win32.IsIconic(hwnd) and state != WindowState.MINIMIZED:
            win32.ShowWindow(hwnd, restore)
        if win32.IsZoomed(hwnd) and (rect is not None or state == WindowState.NORMAL):
            win32.ShowWindow(hwnd, restore)
        if desktop_ids is not None:
            try:
                self.vd.put(hwnd, list(desktop_ids))
            except Exception as e:
                log.warning("window %s not moved to desktops %s: %s", window_id, desktop_ids, e)
        if rect is not None:
            self._move(hwnd, rect)
        if state == WindowState.MAXIMIZED or state == WindowState.FULLSCREEN:   # no fullscreen of our own
            win32.ShowWindow(hwnd, win32.SW_MAXIMIZE)
        elif state == WindowState.MINIMIZED:
            win32.ShowWindow(hwnd, win32.SW_SHOWMINNOACTIVE)
        elif state == WindowState.NORMAL and rect is None and win32.IsIconic(hwnd):
            win32.ShowWindow(hwnd, win32.SW_SHOWNOACTIVATE)
        if on_top is not None:
            win32.SetWindowPos(hwnd, win32.HWND_TOPMOST if on_top else win32.HWND_NOTOPMOST, 0, 0, 0, 0,
                               win32.SWP_NOMOVE | win32.SWP_NOSIZE | win32.SWP_NOACTIVATE)
        if activate and state != WindowState.MINIMIZED:
            win32.SetForegroundWindow(hwnd)

    def _move(self, hwnd, rect: Rect) -> None:
        """To a logical rectangle (frame as seen): in physical pixels, with the invisible
        borders around it. Twice, as the old CyanManager did: a window crossing to a screen of
        another scale resizes itself on arrival, the second time it is where it was asked."""
        screens = [m.screen for m in self._monitors()]
        target = screen_at(screens, rect)
        phys = target.to_physical(rect) if target else rect
        for _ in range(2):
            outer, fb = win32.RECT(), win32.frame_bounds(hwnd)
            win32.GetWindowRect(hwnd, ctypes.byref(outer))
            left = top = right = bottom = 0
            if fb is not None:
                left, top = fb.left - outer.left, fb.top - outer.top
                right, bottom = outer.right - fb.right, outer.bottom - fb.bottom
            if not win32.SetWindowPos(hwnd, None, phys.x - left, phys.y - top, phys.width + left + right,
                                      phys.height + top + bottom, win32.SWP_NOZORDER | win32.SWP_NOACTIVATE):
                err = ctypes.get_last_error()
                if err == win32.ERROR_ACCESS_DENIED:
                    raise PermissionError("it runs as administrator: CyanManager can move it only "
                                          "when it runs as administrator too")
                raise OSError(f"SetWindowPos failed (error {err})")

    def close_window(self, window_id: str) -> None:
        hwnd = int(window_id)
        if not win32.IsWindow(hwnd):
            raise KeyError(f"no window {window_id}")
        win32.PostMessageW(hwnd, win32.WM_CLOSE, 0, 0)

    # ------------------------------------------------------------ virtual desktops

    def switch_desktop(self, desktop_id: str) -> None:
        self.vd.switch(desktop_id)

    def set_display_order(self, connectors) -> None:
        """Windows has only a primary screen: the first of them. It is the one at (0, 0), so
        every screen moves by as much as it is away from there, in one change."""
        attached: dict[str, win32.DEVMODEW] = {}
        i = 0
        while True:
            dd = win32.DISPLAY_DEVICEW()
            dd.cb = ctypes.sizeof(dd)
            if not win32.EnumDisplayDevicesW(None, i, ctypes.byref(dd), 0):
                break
            i += 1
            if dd.StateFlags & win32.DISPLAY_DEVICE_ATTACHED_TO_DESKTOP:
                dm = win32.DEVMODEW()
                dm.dmSize = ctypes.sizeof(dm)
                if win32.EnumDisplaySettingsW(dd.DeviceName, win32.ENUM_CURRENT_SETTINGS, ctypes.byref(dm)):
                    attached[dd.DeviceName] = dm
        primary = next((c for c in connectors if c in attached), None)
        if primary is None:
            raise RuntimeError(f"none of these screens is attached: {', '.join(connectors)}")
        dx, dy = attached[primary].dmPosition.x, attached[primary].dmPosition.y
        if dx == 0 and dy == 0:
            return
        for name, dm in sorted(attached.items(), key=lambda kv: kv[0] != primary):
            dm.dmPosition.x -= dx
            dm.dmPosition.y -= dy
            dm.dmFields = win32.DM_POSITION
            flags = win32.CDS_UPDATEREGISTRY | win32.CDS_NORESET | (win32.CDS_SET_PRIMARY if name == primary else 0)
            r = win32.ChangeDisplaySettingsExW(name, ctypes.byref(dm), None, flags, None)
            if r != win32.DISP_CHANGE_SUCCESSFUL:
                raise RuntimeError(f"Windows refused to move {name}: {r}")
        win32.ChangeDisplaySettingsExW(None, None, None, 0, None)

    def create_desktop(self, name: str) -> str:
        return self.vd.create(name)

    def desktops(self) -> list[VirtualDesktop]:
        return self.vd.list()[0]
