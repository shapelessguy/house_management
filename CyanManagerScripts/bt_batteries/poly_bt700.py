"""The charge of the Poly headset behind a Poly BT700 USB adapter (Windows).

The headset pairs with the adapter, not with Windows, so Windows' Bluetooth battery level
never has it. The adapter speaks Poly's own get/set protocol, tunnelled through HID report
0x07 of its vendor collection (usage page 0xFFA2, usage 0x03); the byte layout is the one
HeadsetControl uses for this adapter (lib/devices/protocols/poly_protocol.hpp, BT700 support
tested there with a Voyager Focus 2):

    frame   07 01 01 10 <len> <addr> 00 00 <op> <group> <item> [value]   (zero padded)
    HELLO   op 01, 01 02: to the adapter (addr 00), then to the headset (addr 20);
            each answered by op 08 from addr 00 / 02. The adapter ignores everything else
            until both are done.
    battery op 02 (GET), group 0A item 1A to the headset; answered by op 03 from addr 02:
            [11] level  [12] number of levels (0 included)  [13] charging
            percent = level * 100 / (levels - 1), as Poly's own software shows it

Commands are OUTPUT reports of 504 bytes (the adapter has no interrupt-OUT endpoint:
HidD_SetOutputReport); answers come as INPUT reports, among others (the headset's
catalogue, events) that are skipped.

    python poly_bt700.py        prints {name: percent}; {} without the adapter or headset
"""
from __future__ import annotations

import ctypes
import time
from ctypes import wintypes as wt

VID, PID = 0x047F, 0x02E6
USAGE_PAGE, USAGE = 0xFFA2, 0x03
NAME = "Poly headset (BT700)"

OUT_SIZE = 504
REPORT_ID = 0x07
HEADER = (0x01, 0x01, 0x10)
ADDR_DONGLE, ADDR_HEADSET, ADDR_HEADSET_REPLY = 0x00, 0x20, 0x02
OP_HELLO, OP_HELLO_ACK, OP_GET, OP_GET_REPLY = 0x01, 0x08, 0x02, 0x03
BATTERY = (0x0A, 0x1A)
HELLO = (0x01, 0x02)

DEADLINE = 3.0          # seconds for the whole exchange: a headset that is off just times out

_hid = ctypes.WinDLL("hid")
_setup = ctypes.WinDLL("setupapi", use_last_error=True)
_k32 = ctypes.WinDLL("kernel32", use_last_error=True)

GENERIC_READ, GENERIC_WRITE = 0x80000000, 0x40000000
FILE_SHARE_RW = 0x3
OPEN_EXISTING = 3
FILE_FLAG_OVERLAPPED = 0x40000000
INVALID_HANDLE = wt.HANDLE(-1).value
WAIT_OBJECT_0 = 0
ERROR_IO_PENDING = 997


class GUID(ctypes.Structure):
    _fields_ = [("a", wt.DWORD), ("b", wt.WORD), ("c", wt.WORD), ("d", ctypes.c_ubyte * 8)]


class SP_DEVICE_INTERFACE_DATA(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("InterfaceClassGuid", GUID), ("Flags", wt.DWORD),
                ("Reserved", ctypes.c_void_p)]


class HIDD_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("Size", wt.ULONG), ("VendorID", wt.USHORT), ("ProductID", wt.USHORT),
                ("VersionNumber", wt.USHORT)]


class HIDP_CAPS(ctypes.Structure):
    _fields_ = [("Usage", wt.USHORT), ("UsagePage", wt.USHORT),
                ("InputReportByteLength", wt.USHORT), ("OutputReportByteLength", wt.USHORT),
                ("FeatureReportByteLength", wt.USHORT), ("Reserved", wt.USHORT * 17),
                ("Counts", wt.USHORT * 10)]


class OVERLAPPED(ctypes.Structure):
    _fields_ = [("Internal", ctypes.c_void_p), ("InternalHigh", ctypes.c_void_p),
                ("Offset", wt.DWORD), ("OffsetHigh", wt.DWORD), ("hEvent", wt.HANDLE)]


_setup.SetupDiGetClassDevsW.restype = ctypes.c_void_p
_setup.SetupDiGetClassDevsW.argtypes = [ctypes.c_void_p, wt.LPCWSTR, wt.HWND, wt.DWORD]
_setup.SetupDiEnumDeviceInterfaces.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                                               wt.DWORD, ctypes.POINTER(SP_DEVICE_INTERFACE_DATA)]
_setup.SetupDiGetDeviceInterfaceDetailW.argtypes = [ctypes.c_void_p, ctypes.POINTER(SP_DEVICE_INTERFACE_DATA),
                                                    ctypes.c_void_p, wt.DWORD, ctypes.POINTER(wt.DWORD),
                                                    ctypes.c_void_p]
_setup.SetupDiDestroyDeviceInfoList.argtypes = [ctypes.c_void_p]
_k32.CreateFileW.restype = wt.HANDLE
_k32.CreateFileW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.c_void_p, wt.DWORD, wt.DWORD, wt.HANDLE]
_k32.CreateEventW.restype = wt.HANDLE
_k32.CreateEventW.argtypes = [ctypes.c_void_p, wt.BOOL, wt.BOOL, wt.LPCWSTR]
_k32.ReadFile.argtypes = [wt.HANDLE, ctypes.c_void_p, wt.DWORD, ctypes.POINTER(wt.DWORD), ctypes.POINTER(OVERLAPPED)]
_k32.GetOverlappedResult.argtypes = [wt.HANDLE, ctypes.POINTER(OVERLAPPED), ctypes.POINTER(wt.DWORD), wt.BOOL]
_k32.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
_k32.CancelIo.argtypes = [wt.HANDLE]
_k32.CloseHandle.argtypes = [wt.HANDLE]
_hid.HidD_GetAttributes.argtypes = [wt.HANDLE, ctypes.POINTER(HIDD_ATTRIBUTES)]
_hid.HidD_GetPreparsedData.argtypes = [wt.HANDLE, ctypes.POINTER(ctypes.c_void_p)]
_hid.HidD_FreePreparsedData.argtypes = [ctypes.c_void_p]
_hid.HidP_GetCaps.argtypes = [ctypes.c_void_p, ctypes.POINTER(HIDP_CAPS)]
_hid.HidD_SetOutputReport.argtypes = [wt.HANDLE, ctypes.c_void_p, wt.ULONG]


def _hid_paths():
    guid = GUID()
    _hid.HidD_GetHidGuid(ctypes.byref(guid))
    devs = _setup.SetupDiGetClassDevsW(ctypes.byref(guid), None, None, 0x12)  # PRESENT | DEVICEINTERFACE
    try:
        i = 0
        while True:
            data = SP_DEVICE_INTERFACE_DATA()
            data.cbSize = ctypes.sizeof(data)
            if not _setup.SetupDiEnumDeviceInterfaces(devs, None, ctypes.byref(guid), i, ctypes.byref(data)):
                return
            i += 1
            need = wt.DWORD()
            _setup.SetupDiGetDeviceInterfaceDetailW(devs, ctypes.byref(data), None, 0, ctypes.byref(need), None)
            buf = ctypes.create_string_buffer(max(need.value, 8))
            ctypes.cast(buf, ctypes.POINTER(wt.DWORD))[0] = 8 if ctypes.sizeof(ctypes.c_void_p) == 8 else 6
            if _setup.SetupDiGetDeviceInterfaceDetailW(devs, ctypes.byref(data), buf, need.value, None, None):
                yield ctypes.wstring_at(ctypes.addressof(buf) + 4)
    finally:
        _setup.SetupDiDestroyDeviceInfoList(devs)


def _open_control():
    """(handle, input report length) of the adapter's 0xFFA2/0x03 collection, or None."""
    for path in _hid_paths():
        if f"vid_{VID:04x}&pid_{PID:04x}" not in path.lower():
            continue
        h = _k32.CreateFileW(path, GENERIC_READ | GENERIC_WRITE, FILE_SHARE_RW, None,
                             OPEN_EXISTING, FILE_FLAG_OVERLAPPED, None)
        if h in (None, INVALID_HANDLE):
            continue
        pp = ctypes.c_void_p()
        caps = HIDP_CAPS()
        if _hid.HidD_GetPreparsedData(h, ctypes.byref(pp)):
            _hid.HidP_GetCaps(pp, ctypes.byref(caps))
            _hid.HidD_FreePreparsedData(pp)
        if caps.UsagePage == USAGE_PAGE and caps.Usage == USAGE:
            return h, caps.InputReportByteLength
        _k32.CloseHandle(h)
    return None


def _frame(op: int, group: int, item: int, addr: int) -> ctypes.Array:
    buf = (ctypes.c_ubyte * OUT_SIZE)()
    buf[0] = REPORT_ID
    buf[1:4] = HEADER
    buf[4] = 0x06 if op == OP_GET else 0x07
    buf[5] = addr
    buf[8], buf[9], buf[10] = op, group, item
    return buf


class _Link:
    def __init__(self, handle, in_len: int, deadline: float):
        self.h, self.in_len, self.deadline = handle, in_len, deadline
        self.event = _k32.CreateEventW(None, True, False, None)

    def close(self) -> None:
        _k32.CloseHandle(self.event)
        _k32.CloseHandle(self.h)

    def send(self, op, group, item, addr) -> None:
        buf = _frame(op, group, item, addr)
        if not _hid.HidD_SetOutputReport(self.h, buf, OUT_SIZE):
            raise OSError(f"the BT700 refused the command (error {ctypes.get_last_error()})")

    def _read(self) -> bytes | None:
        """One INPUT report, or None once the deadline has passed."""
        left = self.deadline - time.monotonic()
        if left <= 0:
            return None
        buf = (ctypes.c_ubyte * self.in_len)()
        ov = OVERLAPPED()
        ov.hEvent = self.event
        _k32.ResetEvent(self.event)
        got = wt.DWORD()
        if not _k32.ReadFile(self.h, buf, self.in_len, ctypes.byref(got), ctypes.byref(ov)):
            if ctypes.get_last_error() != ERROR_IO_PENDING:
                raise OSError(f"reading the BT700 failed (error {ctypes.get_last_error()})")
            if _k32.WaitForSingleObject(self.event, int(left * 1000)) != WAIT_OBJECT_0:
                _k32.CancelIo(self.h)
                _k32.GetOverlappedResult(self.h, ctypes.byref(ov), ctypes.byref(got), True)
                return None
            _k32.GetOverlappedResult(self.h, ctypes.byref(ov), ctypes.byref(got), False)
        return bytes(buf[:got.value])

    def await_reply(self, op, group, item, addr, min_len=11) -> bytes | None:
        """The reply that matches, skipping the rest (catalogue fragments, events)."""
        while (r := self._read()) is not None:
            if (len(r) >= max(min_len, 11) and r[0] == REPORT_ID and tuple(r[1:4]) == HEADER
                    and r[5] == addr and r[8] == op and r[9] == group and r[10] == item):
                return r
        return None


def connected_devices() -> dict[str, int]:
    """{NAME: percent} when the adapter is plugged in and its headset answers, else {}."""
    opened = _open_control()
    if opened is None:
        return {}
    link = _Link(*opened, deadline=time.monotonic() + DEADLINE)
    try:
        link.send(OP_HELLO, *HELLO, ADDR_DONGLE)
        if link.await_reply(OP_HELLO_ACK, *HELLO, ADDR_DONGLE) is None:
            return {}
        link.send(OP_HELLO, *HELLO, ADDR_HEADSET)
        if link.await_reply(OP_HELLO_ACK, *HELLO, ADDR_HEADSET_REPLY) is None:
            return {}                    # the headset is off or out of range
        link.send(OP_GET, *BATTERY, ADDR_HEADSET)
        r = link.await_reply(OP_GET_REPLY, *BATTERY, ADDR_HEADSET_REPLY, min_len=14)
        if r is None or r[12] < 2:
            return {}
        return {NAME: min(100, r[11] * 100 // (r[12] - 1))}
    finally:
        link.close()


if __name__ == "__main__":
    import json
    import sys
    if "--raw" in sys.argv[1:]:          # the battery reply's bytes, to check the layout
        opened = _open_control()
        if opened:
            link = _Link(*opened, deadline=time.monotonic() + DEADLINE)
            link.send(OP_HELLO, *HELLO, ADDR_DONGLE)
            print("dongle hello:", link.await_reply(OP_HELLO_ACK, *HELLO, ADDR_DONGLE))
            link.send(OP_HELLO, *HELLO, ADDR_HEADSET)
            print("headset hello:", link.await_reply(OP_HELLO_ACK, *HELLO, ADDR_HEADSET_REPLY))
            link.send(OP_GET, *BATTERY, ADDR_HEADSET)
            r = link.await_reply(OP_GET_REPLY, *BATTERY, ADDR_HEADSET_REPLY, min_len=14)
            print("battery:", r.hex(" ")[:60] if r else None)
            link.close()
    t = time.monotonic()
    print(json.dumps(connected_devices()), f"in {time.monotonic() - t:.2f} s")
