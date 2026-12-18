"""Single screens on and off through the monitor itself on Windows: DDC/CI's power mode
(VCP D6), by dxva2's monitor configuration calls, as ddc.py does with ddcutil on Linux.
Windows' own standby (SC_MONITORPOWER) can only put every screen to sleep at once.

A screen is found by its device name (\\\\.\\DISPLAY1: the connector of Devices), the
physical monitor behind it asked directly. A monitor without DDC/CI (a TV, or DDC/CI off in
its own menu) does not answer: said in the log, the others still switched. A monitor waking
up drops the DDC answer: "on" is checked and sent again.
"""
from __future__ import annotations

import ctypes
import logging
import threading
import time
from ctypes import wintypes as W

from ..common import ddc_inputs
from . import win32

log = logging.getLogger(__name__)
VCP_POWER, ON, OFF = 0xD6, 1, 4     # D6: 1 on, 4 off (DPM off)


class PHYSICAL_MONITOR(ctypes.Structure):
    _fields_ = [("hPhysicalMonitor", W.HANDLE), ("szPhysicalMonitorDescription", W.WCHAR * 128)]


_dxva2 = None


def _api():
    global _dxva2
    if _dxva2 is None:
        d = ctypes.WinDLL("dxva2", use_last_error=True)
        p = win32._proto
        _dxva2 = {
            "count": p(d, "GetNumberOfPhysicalMonitorsFromHMONITOR", W.BOOL, W.HMONITOR, ctypes.POINTER(W.DWORD)),
            "get": p(d, "GetPhysicalMonitorsFromHMONITOR", W.BOOL, W.HMONITOR, W.DWORD, ctypes.POINTER(PHYSICAL_MONITOR)),
            "destroy": p(d, "DestroyPhysicalMonitors", W.BOOL, W.DWORD, ctypes.POINTER(PHYSICAL_MONITOR)),
            "set": p(d, "SetVCPFeature", W.BOOL, W.HANDLE, ctypes.c_ubyte, W.DWORD),
            "read": p(d, "GetVCPFeatureAndVCPFeatureReply", W.BOOL, W.HANDLE, ctypes.c_ubyte, ctypes.c_void_p,
                      ctypes.POINTER(W.DWORD), ctypes.POINTER(W.DWORD)),
            "caps_len": p(d, "GetCapabilitiesStringLength", W.BOOL, W.HANDLE, ctypes.POINTER(W.DWORD)),
            "caps": p(d, "CapabilitiesRequestAndCapabilitiesReply", W.BOOL, W.HANDLE, ctypes.c_char_p, W.DWORD),
        }
    return _dxva2


def _hmonitors() -> dict[str, int]:
    """{"\\\\.\\DISPLAY1": HMONITOR} of the screens Windows shows now."""
    handles: list[int] = []

    def found(hmon, _hdc, _rect, _lp):
        handles.append(hmon)
        return True
    win32.EnumDisplayMonitors(None, None, win32.MONITORENUMPROC(found), 0)
    out = {}
    for h in handles:
        mi = win32.MONITORINFOEXW()
        mi.cbSize = ctypes.sizeof(mi)
        if win32.GetMonitorInfoW(h, ctypes.byref(mi)):
            out[mi.szDevice.casefold()] = h
    return out


class _Physical:
    """The physical monitors behind one screen (one, but for a mirrored or a split one),
    released when done."""

    def __init__(self, hmon: int):
        api, n = _api(), W.DWORD()
        self.arr = None
        if api["count"](hmon, ctypes.byref(n)) and n.value:
            arr = (PHYSICAL_MONITOR * n.value)()
            if api["get"](hmon, n.value, arr):
                self.arr = arr

    def __enter__(self) -> list[int]:
        return [m.hPhysicalMonitor for m in self.arr] if self.arr is not None else []

    def __exit__(self, *_):
        if self.arr is not None:
            _api()["destroy"](len(self.arr), self.arr)


def _send(hmon: int, want: int) -> bool:
    with _Physical(hmon) as handles:
        return any([bool(_api()["set"](h, VCP_POWER, want)) for h in handles])


def _mode(hmon: int) -> int | None:
    with _Physical(hmon) as handles:
        for h in handles:
            cur, top = W.DWORD(), W.DWORD()
            if _api()["read"](h, VCP_POWER, None, ctypes.byref(cur), ctypes.byref(top)):
                return cur.value
    return None


def _parallel(fn, items: list) -> None:
    threads = [threading.Thread(target=fn, args=(i,), daemon=True) for i in items]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)


def set_power(screens: list[dict], on: bool) -> None:
    """These screens ({"connector", "name"}) on or off together, every one at the same moment.
    Off: sent once and left alone (a monitor in standby does not answer). On: each checked
    and sent again only if it did not take."""
    want = ON if on else OFF
    by_name = _hmonitors()
    pending = []
    for s in screens:
        h = by_name.get(str(s.get("connector", "")).casefold())
        if h is None:
            log.info("screen %s (%s): not among Windows' screens now", s.get("connector"), s.get("name"))
        else:
            pending.append((s, h))
    sent: dict[int, bool] = {}

    def send(item):
        sent[item[1]] = _send(item[1], want)

    _parallel(send, pending)
    for s, h in pending:
        if not sent.get(h):
            log.info("screen %s (%s): no DDC/CI answer", s["connector"], s["name"])
    if not on:
        return
    pending = [p for p in pending if sent.get(p[1])]
    for _ in range(3):
        time.sleep(1.0)
        modes: dict[int, int | None] = {}
        _parallel(lambda item: modes.__setitem__(item[1], _mode(item[1])), pending)
        pending = [p for p in pending if modes.get(p[1]) != ON]
        if not pending:
            return
        _parallel(send, pending)
    for s, _ in pending:
        log.warning("DDC: screen %s (%s) did not turn on", s["connector"], s["name"])


# ------------------------------------------------------------ inputs (VCP 60)

_listed: dict[str, list[int]] = {}    # each screen's inputs from its capabilities: asked once


def _read(h, code: int) -> int | None:
    cur, top = W.DWORD(), W.DWORD()
    return cur.value if _api()["read"](h, code, None, ctypes.byref(cur), ctypes.byref(top)) else None


def _capabilities(h) -> str:
    n = W.DWORD()
    if not _api()["caps_len"](h, ctypes.byref(n)) or not n.value:
        return ""
    buf = ctypes.create_string_buffer(n.value)
    return buf.value.decode("ascii", "replace") if _api()["caps"](h, buf, n.value) else ""


def inputs(screens: list[dict]) -> dict[str, dict]:
    """{connector: {"current": 3 or None, "choices": [{"value", "name"}]}} for those that answer."""
    by_name, out = _hmonitors(), {}

    def ask(s: dict) -> None:
        conn = str(s.get("connector", ""))
        h = by_name.get(conn.casefold())
        if h is None:
            return
        with _Physical(h) as handles:
            for ph in handles:
                current = _read(ph, ddc_inputs.VCP_INPUT)
                if current is None:
                    continue
                if conn not in _listed:
                    _listed[conn] = ddc_inputs.from_capabilities(_capabilities(ph))
                out[conn] = {"current": current, "choices": ddc_inputs.choices(_listed[conn], current)}
                return
    _parallel(ask, screens)
    return out


def set_input(connector: str, value: int) -> None:
    h = _hmonitors().get(connector.casefold())
    if h is None:
        raise RuntimeError(f"{connector} is not among Windows' screens now")
    with _Physical(h) as handles:
        if not any([bool(_api()["set"](ph, ddc_inputs.VCP_INPUT, value)) for ph in handles]):
            raise RuntimeError(f"the screen on {connector} does not answer DDC/CI")
