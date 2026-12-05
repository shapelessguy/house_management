"""The hardware monitor's sensors on Windows: the FPS of the game RivaTuner Statistics Server
draws on (its shared memory, "RTSSSharedMemoryV2"). CPU load, memory, network and disks are
psutil's, the NVIDIA GPU NVML's (common/sensors.py).

RivaTuner runs as administrator: its memory is read in the admin helper (`SharedMemory`,
called through `Helper`).
"""
from __future__ import annotations

import ctypes
import struct
from ctypes import wintypes

FILE_MAP_READ = 0x0004
ERROR_FILE_NOT_FOUND = 2

RTSS = "RTSSSharedMemoryV2"
RTSS_SIGNATURE = 0x52545353      # 'RTSS'
RTSS_HEADER = struct.Struct("<IIIII")      # signature, version, app entry size, app array offset, app array size
RTSS_APP = struct.Struct("<I260sIIII")     # pid, name, flags, time0, time1, frames (then the frame time...)
RTSS_FRAMETIME = 4 + 260 + 4 * 4           # dwFrameTime, after frames


def _open(name: str) -> bytes | None:
    """The shared memory's bytes now, or None if no program has it (the program not running)."""
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenFileMappingW.restype = wintypes.HANDLE
    k32.OpenFileMappingW.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR)
    k32.MapViewOfFile.restype = ctypes.c_void_p
    k32.MapViewOfFile.argtypes = (wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, ctypes.c_size_t)
    k32.UnmapViewOfFile.argtypes = (ctypes.c_void_p,)
    k32.CloseHandle.argtypes = (wintypes.HANDLE,)

    class MBI(ctypes.Structure):
        _fields_ = [("BaseAddress", ctypes.c_void_p), ("AllocationBase", ctypes.c_void_p),
                    ("AllocationProtect", wintypes.DWORD), ("PartitionId", wintypes.WORD),
                    ("RegionSize", ctypes.c_size_t), ("State", wintypes.DWORD), ("Protect", wintypes.DWORD),
                    ("Type", wintypes.DWORD)]
    k32.VirtualQuery.argtypes = (ctypes.c_void_p, ctypes.POINTER(MBI), ctypes.c_size_t)

    handle = k32.OpenFileMappingW(FILE_MAP_READ, False, name)
    if not handle:
        err = ctypes.get_last_error()
        if err == ERROR_FILE_NOT_FOUND:
            return None
        raise OSError(err, f"cannot open {name}: {ctypes.FormatError(err)}")
    try:
        view = k32.MapViewOfFile(handle, FILE_MAP_READ, 0, 0, 0)
        if not view:
            err = ctypes.get_last_error()
            raise OSError(err, f"cannot read {name}: {ctypes.FormatError(err)}")
        try:
            mbi = MBI()
            k32.VirtualQuery(view, ctypes.byref(mbi), ctypes.sizeof(mbi))
            return ctypes.string_at(view, mbi.RegionSize)
        finally:
            k32.UnmapViewOfFile(view)
    finally:
        k32.CloseHandle(handle)


def rivatuner(data: bytes) -> list[dict]:
    """The FPS of the game RivaTuner draws on (the one that drew a frame last)."""
    sig, _, entry, offset, count = RTSS_HEADER.unpack_from(data)
    if sig != RTSS_SIGNATURE:
        return []
    best = None
    for i in range(count):
        at = offset + i * entry
        pid, name, _, t0, t1, frames = RTSS_APP.unpack_from(data, at)
        if pid and t1 > t0 and (best is None or t1 > best[3]):
            frametime = struct.unpack_from("<I", data, at + RTSS_FRAMETIME)[0]
            best = (name, frames, t1 - t0, t1, frametime)
    if best is None:
        return []
    name, frames, span, _, frametime = best
    return [{"id": "fps", "group": "FPS", "name": "Framerate", "unit": "fps", "value": 1000.0 * frames / span},
            {"id": "frametime", "group": "FPS", "name": "Frametime", "unit": "ms", "value": frametime / 1000.0}]


class SharedMemory:
    """RivaTuner's FPS (in the admin helper)."""

    def sensors(self) -> tuple[list[dict], list[str]]:
        rtss = _open(RTSS)
        if rtss is None:
            return [], ["RivaTuner Statistics Server is not running: no FPS"]
        return rivatuner(rtss), []


class Helper:
    """SharedMemory, read by the admin helper."""
    title = "RivaTuner"

    def __init__(self, helper):
        self.helper = helper

    def read(self) -> tuple[list[dict], list[str]]:
        return self.helper.call("sensors")
