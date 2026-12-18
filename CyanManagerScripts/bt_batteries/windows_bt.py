"""The charge of the Bluetooth devices connected to this PC (Windows), as Settings shows it.

Windows keeps it on the device's devnodes as DEVPKEY_Bluetooth_Battery (a byte, 0-100),
for classic devices (headsets, through the hands-free profile) and Bluetooth LE ones (mice,
keyboards, through the battery service). It reads it through SetupAPI: no PowerShell, no
window, a few milliseconds.

A physical device has several devnodes (one per profile), all with the same container id:
it is reported once, by the name of its main devnode (BTHENUM\\DEV_... or BTHLE\\DEV_...).
Only present devnodes count: a device that is paired but switched off or out of range has
none, so it is not in the list.

    python windows_bt.py        prints {name: percent}
"""
from __future__ import annotations

import ctypes
import uuid
from ctypes import wintypes

_setupapi = ctypes.WinDLL("setupapi", use_last_error=True)

DIGCF_PRESENT = 0x2
DIGCF_ALLCLASSES = 0x4
INVALID_HANDLE = ctypes.c_void_p(-1).value

DEVPROP_TYPE_BYTE = 0x3
DEVPROP_TYPE_BOOLEAN = 0x11
DEVPROP_TYPE_GUID = 0xD
DEVPROP_TYPE_STRING = 0x12


class GUID(ctypes.Structure):
    _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD),
                ("Data3", wintypes.WORD), ("Data4", ctypes.c_ubyte * 8)]

    @classmethod
    def of(cls, text: str) -> "GUID":
        return cls.from_buffer_copy(uuid.UUID(text).bytes_le)


class DEVPROPKEY(ctypes.Structure):
    _fields_ = [("fmtid", GUID), ("pid", wintypes.ULONG)]


class SP_DEVINFO_DATA(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("ClassGuid", GUID),
                ("DevInst", wintypes.DWORD), ("Reserved", ctypes.c_void_p)]


def _key(fmtid: str, pid: int) -> DEVPROPKEY:
    return DEVPROPKEY(GUID.of(fmtid), pid)


BATTERY = _key("104EA319-6EE2-4701-BD47-8DDBF425BBE5", 2)        # DEVPKEY_Bluetooth_Battery
FRIENDLY_NAME = _key("A45C254E-DF1C-4EFD-8020-67D146A850E0", 14)  # DEVPKEY_Device_FriendlyName
DEVICE_DESC = _key("A45C254E-DF1C-4EFD-8020-67D146A850E0", 2)     # DEVPKEY_Device_DeviceDesc
CONTAINER_ID = _key("8C7ED206-3F8A-4827-B3AB-AE9E1FAEFC6C", 2)    # DEVPKEY_Device_ContainerId

_setupapi.SetupDiGetClassDevsW.restype = ctypes.c_void_p
_setupapi.SetupDiGetClassDevsW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR, wintypes.HWND, wintypes.DWORD]
_setupapi.SetupDiEnumDeviceInfo.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(SP_DEVINFO_DATA)]
_setupapi.SetupDiGetDevicePropertyW.argtypes = [
    ctypes.c_void_p, ctypes.POINTER(SP_DEVINFO_DATA), ctypes.POINTER(DEVPROPKEY),
    ctypes.POINTER(wintypes.ULONG), ctypes.c_void_p, wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD), wintypes.DWORD]
_setupapi.SetupDiGetDeviceInstanceIdW.argtypes = [
    ctypes.c_void_p, ctypes.POINTER(SP_DEVINFO_DATA), wintypes.LPWSTR, wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD)]
_setupapi.SetupDiDestroyDeviceInfoList.argtypes = [ctypes.c_void_p]


def _prop(devs, info, key: DEVPROPKEY):
    """The property's value (int, bool, str or uuid), or None when the devnode lacks it."""
    kind = wintypes.ULONG()
    buf = (ctypes.c_byte * 1024)()
    size = wintypes.DWORD()
    if not _setupapi.SetupDiGetDevicePropertyW(devs, ctypes.byref(info), ctypes.byref(key),
                                               ctypes.byref(kind), buf, len(buf), ctypes.byref(size), 0):
        return None
    raw = bytes(buf[:size.value])
    if kind.value == DEVPROP_TYPE_BYTE:
        return raw[0]
    if kind.value == DEVPROP_TYPE_BOOLEAN:
        return raw[0] != 0
    if kind.value == DEVPROP_TYPE_GUID:
        return uuid.UUID(bytes_le=raw[:16])
    if kind.value == DEVPROP_TYPE_STRING:
        return raw.decode("utf-16-le").rstrip("\0")
    return None


def _instance_id(devs, info) -> str:
    buf = ctypes.create_unicode_buffer(512)
    if not _setupapi.SetupDiGetDeviceInstanceIdW(devs, ctypes.byref(info), buf, len(buf), None):
        return ""
    return buf.value


def _devnodes():
    """(instance id, battery or None, name, container id) for every present devnode."""
    devs = _setupapi.SetupDiGetClassDevsW(None, None, None, DIGCF_PRESENT | DIGCF_ALLCLASSES)
    if devs in (None, INVALID_HANDLE):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        i = 0
        while True:
            info = SP_DEVINFO_DATA()
            info.cbSize = ctypes.sizeof(SP_DEVINFO_DATA)
            if not _setupapi.SetupDiEnumDeviceInfo(devs, i, ctypes.byref(info)):
                break
            i += 1
            iid = _instance_id(devs, info)
            if not iid.upper().startswith(("BTHENUM\\", "BTHLE\\", "BTHLEDEVICE\\")):
                continue
            name = _prop(devs, info, FRIENDLY_NAME) or _prop(devs, info, DEVICE_DESC) or iid
            yield iid, _prop(devs, info, BATTERY), name, _prop(devs, info, CONTAINER_ID)
    finally:
        _setupapi.SetupDiDestroyDeviceInfoList(devs)


def _is_main(iid: str) -> bool:
    return iid.upper().startswith(("BTHENUM\\DEV_", "BTHLE\\DEV_"))


def connected_devices() -> dict[str, int]:
    """{device name: percent} for every connected Bluetooth device that reports its charge."""
    nodes = list(_devnodes())
    names = {c: n for iid, _, n, c in nodes if c and _is_main(iid)}
    found: dict[str, int] = {}
    seen: set = set()
    for iid, battery, name, container in nodes:
        if battery is None or not 0 <= battery <= 100:
            continue
        group = container or iid
        if group in seen:
            continue
        seen.add(group)
        found[names.get(container, name)] = int(battery)
    return found


if __name__ == "__main__":
    import json
    print(json.dumps(connected_devices(), indent=1, ensure_ascii=False))
