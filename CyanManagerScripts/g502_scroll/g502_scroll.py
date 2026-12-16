"""Take the Logitech G502's wheel out of hi-res mode on Windows: one notch, one scroll step.

    python g502_scroll.py status              print the wheel's mode
    python g502_scroll.py off [--wait SECS]   switch hi-res off; --wait: retry while the mouse
                                              does not answer (off, asleep), up to SECS seconds
    python g502_scroll.py on                  switch it on (to test)

Linux (and G HUB) put the wheel in hi-res mode (HID++ feature 0x2121): 8 reports per notch.
The mouse keeps the mode as long as it has power, so after a dock/KVM switch from the Linux PC
or a reboot from Linux it still sends 8 reports per notch, and Windows' own driver scrolls a
full notch for each (about 24 lines a click). This sends the receiver the command G HUB sends.
Turning the mouse off and on also resets it.

CyanManager's function "G502 scroll fix" runs `off --wait 30` whenever trigger.py sees the
receiver (046D:C547, Lightspeed) appear. What it does goes to g502_scroll.log.
"""
import ctypes
import ctypes.wintypes as wt
import logging
import logging.handlers
import sys
import time
from pathlib import Path

RECEIVER = "vid_046d&pid_c547&mi_02&col02"   # the receiver's HID++ long-report collection
SW_ID = 0x0A        # our HID++ software id, to tell our replies from others
F_HIRES_WHEEL, F_HIRES_SCROLL = 0x2121, 0x2120

log = logging.getLogger("g502_scroll")

# ---------------------------------------------------------------- Win32 HID

class GUID(ctypes.Structure):
    _fields_ = [("d1", wt.DWORD), ("d2", wt.WORD), ("d3", wt.WORD), ("d4", ctypes.c_ubyte * 8)]

class SP_DEVICE_INTERFACE_DATA(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("guid", GUID), ("flags", wt.DWORD), ("reserved", ctypes.c_size_t)]

class OVERLAPPED(ctypes.Structure):
    _fields_ = [("Internal", ctypes.c_size_t), ("InternalHigh", ctypes.c_size_t),
                ("Offset", wt.DWORD), ("OffsetHigh", wt.DWORD), ("hEvent", wt.HANDLE)]

hid = ctypes.WinDLL("hid")
setupapi = ctypes.WinDLL("setupapi", use_last_error=True)
k32 = ctypes.WinDLL("kernel32", use_last_error=True)

setupapi.SetupDiGetClassDevsW.restype = ctypes.c_void_p
setupapi.SetupDiGetClassDevsW.argtypes = [ctypes.POINTER(GUID), wt.LPCWSTR, wt.HWND, wt.DWORD]
setupapi.SetupDiEnumDeviceInterfaces.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(GUID),
                                                 wt.DWORD, ctypes.POINTER(SP_DEVICE_INTERFACE_DATA)]
setupapi.SetupDiGetDeviceInterfaceDetailW.argtypes = [ctypes.c_void_p, ctypes.POINTER(SP_DEVICE_INTERFACE_DATA),
                                                      ctypes.c_void_p, wt.DWORD, ctypes.POINTER(wt.DWORD), ctypes.c_void_p]
setupapi.SetupDiDestroyDeviceInfoList.argtypes = [ctypes.c_void_p]
k32.CreateFileW.restype = wt.HANDLE
k32.CreateFileW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.c_void_p, wt.DWORD, wt.DWORD, wt.HANDLE]
k32.CreateEventW.restype = wt.HANDLE
k32.CreateEventW.argtypes = [ctypes.c_void_p, wt.BOOL, wt.BOOL, wt.LPCWSTR]
k32.ReadFile.argtypes = [wt.HANDLE, ctypes.c_void_p, wt.DWORD, ctypes.c_void_p, ctypes.POINTER(OVERLAPPED)]
k32.WriteFile.argtypes = [wt.HANDLE, ctypes.c_void_p, wt.DWORD, ctypes.c_void_p, ctypes.POINTER(OVERLAPPED)]
k32.GetOverlappedResult.argtypes = [wt.HANDLE, ctypes.POINTER(OVERLAPPED), ctypes.POINTER(wt.DWORD), wt.BOOL]
k32.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
k32.ResetEvent.argtypes = [wt.HANDLE]
k32.CancelIoEx.argtypes = [wt.HANDLE, ctypes.POINTER(OVERLAPPED)]
k32.CloseHandle.argtypes = [wt.HANDLE]

INVALID_HANDLE = wt.HANDLE(-1).value
ERROR_IO_PENDING = 997


def find_receiver() -> str | None:
    """The device path of the receiver's HID++ collection, None when it is not plugged in."""
    guid = GUID()
    hid.HidD_GetHidGuid(ctypes.byref(guid))
    devs = setupapi.SetupDiGetClassDevsW(ctypes.byref(guid), None, None, 0x12)  # PRESENT | DEVICEINTERFACE
    if not devs or devs == INVALID_HANDLE:
        return None
    try:
        i = 0
        while True:
            data = SP_DEVICE_INTERFACE_DATA(cbSize=ctypes.sizeof(SP_DEVICE_INTERFACE_DATA))
            if not setupapi.SetupDiEnumDeviceInterfaces(devs, None, ctypes.byref(guid), i, ctypes.byref(data)):
                return None
            i += 1
            need = wt.DWORD()
            setupapi.SetupDiGetDeviceInterfaceDetailW(devs, ctypes.byref(data), None, 0, ctypes.byref(need), None)
            buf = ctypes.create_string_buffer(need.value)
            ctypes.c_uint32.from_buffer(buf).value = 8 if ctypes.sizeof(ctypes.c_void_p) == 8 else 6
            if setupapi.SetupDiGetDeviceInterfaceDetailW(devs, ctypes.byref(data), buf, need, None, None):
                path = ctypes.wstring_at(ctypes.addressof(buf) + 4)
                if RECEIVER in path.lower():
                    return path
    finally:
        setupapi.SetupDiDestroyDeviceInfoList(devs)


class HidppError(Exception):
    pass


class Receiver:
    """The receiver's HID++ long-report collection, opened for overlapped reads and writes."""

    def __init__(self, path: str):
        self.h = k32.CreateFileW(path, 0xC0000000, 3, None, 3, 0x40000000, None)  # R/W, shared, OVERLAPPED
        if self.h == INVALID_HANDLE:
            raise OSError(ctypes.get_last_error(), "cannot open the receiver")
        self.rov, self.wov = OVERLAPPED(), OVERLAPPED()
        self.rov.hEvent = k32.CreateEventW(None, True, False, None)
        self.wov.hEvent = k32.CreateEventW(None, True, False, None)
        self.rbuf = ctypes.create_string_buffer(64)
        self.wbuf = ctypes.create_string_buffer(20)
        self.pending = False

    def close(self):
        if self.pending:
            k32.CancelIoEx(self.h, ctypes.byref(self.rov))
            k32.GetOverlappedResult(self.h, ctypes.byref(self.rov), ctypes.byref(wt.DWORD()), True)
        for h in (self.rov.hEvent, self.wov.hEvent, self.h):
            k32.CloseHandle(h)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def write(self, data: bytes):
        ctypes.memmove(self.wbuf, data, 20)
        k32.ResetEvent(self.wov.hEvent)
        if not k32.WriteFile(self.h, self.wbuf, 20, None, ctypes.byref(self.wov)):
            if ctypes.get_last_error() != ERROR_IO_PENDING:
                raise OSError(ctypes.get_last_error(), "write to the receiver failed")
            if k32.WaitForSingleObject(self.wov.hEvent, 1000) != 0:
                k32.CancelIoEx(self.h, ctypes.byref(self.wov))
                raise OSError(0, "write to the receiver timed out")
        k32.GetOverlappedResult(self.h, ctypes.byref(self.wov), ctypes.byref(wt.DWORD()), True)

    def read(self, ms: int) -> bytes | None:
        if not self.pending:
            k32.ResetEvent(self.rov.hEvent)
            if not k32.ReadFile(self.h, self.rbuf, 64, None, ctypes.byref(self.rov)):
                if ctypes.get_last_error() != ERROR_IO_PENDING:
                    raise OSError(ctypes.get_last_error(), "read from the receiver failed")
            self.pending = True
        if k32.WaitForSingleObject(self.rov.hEvent, max(1, ms)) != 0:
            return None
        n = wt.DWORD()
        k32.GetOverlappedResult(self.h, ctypes.byref(self.rov), ctypes.byref(n), False)
        self.pending = False
        return self.rbuf.raw[:n.value]

    def call(self, dev: int, feat: int, func: int, *args: int, timeout: float = 0.5) -> bytes | None:
        """A HID++ 2.0 request: the reply's parameters, None if nobody answered."""
        fs = (func << 4) | SW_ID
        self.write(bytes([0x11, dev, feat, fs, *args]).ljust(20, b"\0"))
        end = time.monotonic() + timeout
        while (left := end - time.monotonic()) > 0:
            r = self.read(int(left * 1000))
            if not r or len(r) < 7 or r[0] != 0x11 or r[1] != dev:
                continue
            if r[2] == feat and r[3] == fs:
                return r[4:]
            if r[2] == 0xFF and r[3] == feat and r[4] == fs:
                raise HidppError(f"HID++ error 0x{r[5]:02X}")
        return None

# ---------------------------------------------------------------- the wheel

def find_wheel(rx: Receiver):
    """(slot, feature id, feature index) of the mouse's hi-res wheel; None when no mouse answers."""
    for dev in range(1, 7):
        try:
            r = rx.call(dev, 0x00, 0, F_HIRES_WHEEL >> 8, F_HIRES_WHEEL & 0xFF)
        except HidppError:
            continue
        if r is None:
            continue
        if r[0]:
            return dev, F_HIRES_WHEEL, r[0]
        r = rx.call(dev, 0x00, 0, F_HIRES_SCROLL >> 8, F_HIRES_SCROLL & 0xFF)
        return dev, F_HIRES_SCROLL, (r[0] if r else 0)
    return None


def get_hires(rx: Receiver, dev: int, fid: int, idx: int) -> bool | None:
    r = rx.call(dev, idx, 1 if fid == F_HIRES_WHEEL else 0)
    if r is None:
        return None
    return bool(r[0] & (0x02 if fid == F_HIRES_WHEEL else 0x01))


def set_hires(rx: Receiver, dev: int, fid: int, idx: int, on: bool) -> None:
    if fid == F_HIRES_WHEEL:
        mode = rx.call(dev, idx, 1)[0] & 0x04          # keep "invert", HID (not HID++) reports
        rx.call(dev, idx, 2, mode | (0x02 if on else 0))
    else:
        rx.call(dev, idx, 1, 1 if on else 0)


def check(path: str, want_on: bool = False) -> bool:
    """Puts the wheel in the mode wanted. True once the mouse answered (done), False to try again."""
    with Receiver(path) as rx:
        found = find_wheel(rx)
        if not found:
            return False
        dev, fid, idx = found
        if not idx:
            log.info("the mouse in slot %d has no hi-res wheel feature", dev)
            return True
        on = get_hires(rx, dev, fid, idx)
        if on is None:
            return False
        if on != want_on:
            set_hires(rx, dev, fid, idx, want_on)
            log.info("hi-res wheel was %s: turned %s (slot %d, feature %04X)",
                     "on" if on else "off", "on" if want_on else "off", dev, fid)
        else:
            log.info("hi-res wheel already %s", "on" if on else "off")
        return True


def set_mode(want_on: bool, wait: float = 0) -> bool:
    """Retries for `wait` seconds while the receiver is missing or the mouse does not answer."""
    end = time.monotonic() + wait
    while True:
        path = find_receiver()
        if path and check(path, want_on):
            return True
        if time.monotonic() >= end:
            log.warning("gave up: %s", "no mouse answered" if path else "receiver not found")
            return False
        time.sleep(2)


def main():
    args = sys.argv[1:]
    cmd = args[0] if args else ""
    wait = float(args[args.index("--wait") + 1]) if "--wait" in args else 0
    handlers = [logging.handlers.RotatingFileHandler(Path(__file__).resolve().with_suffix(".log"),
                                                     maxBytes=100_000, backupCount=1, encoding="utf-8")]
    if sys.stderr:                       # pythonw has none
        handlers.append(logging.StreamHandler())
    logging.basicConfig(level=logging.INFO, handlers=handlers, format="%(asctime)s %(message)s")
    if cmd == "status":
        path = find_receiver()
        if not path:
            sys.exit("receiver not found")
        with Receiver(path) as rx:
            found = find_wheel(rx)
            if not found or not found[2]:
                sys.exit("no mouse answered" if not found else "no hi-res wheel feature")
            print(f"slot {found[0]}, feature {found[1]:04X}: hi-res {'on' if get_hires(rx, *found) else 'off'}")
    elif cmd in ("on", "off"):
        sys.exit(0 if set_mode(cmd == "on", wait) else 1)
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
