"""The hardware monitor's sensors on Windows: a game's FPS. CPU load, memory, network and
disks are psutil's, the NVIDIA GPU NVML's (common/sensors.py).

The FPS is PresentMon's (presentmon/, Intel's, bundled): it reads the frames every program
presents from Windows' own events (ETW), nothing put into the game, so games that refuse
overlays (CS2's Trusted Mode) are measured too. ETW needs administrator: it runs in the
admin helper (`PresentMon`, called through `Helper`), started at the first reading and kept
running, tied to the helper (it ends with it).
"""
from __future__ import annotations

import csv
import ctypes
import logging
import subprocess
import threading
import time
from collections import deque
from ctypes import wintypes
from pathlib import Path

log = logging.getLogger(__name__)

PRESENTMON = Path(__file__).parent / "presentmon" / "PresentMon.exe"
PRESENTMON_ARGS = ("--output_stdout", "--no_console_stats", "--session_name", "CyanManager",
                   "--stop_existing_session", "--no_track_input", "--no_track_gpu",
                   "--exclude", "dwm.exe")
WINDOW_MS = 1000.0      # the FPS over the last second of a program's frames
STALE_S = 2.0           # a program that presented nothing for this long is no longer counted
RETRY_S = 60.0          # PresentMon ended: started again this long after its last start

def _fps(frametimes: list[float]) -> list[dict]:
    mean = sum(frametimes) / len(frametimes)
    return [{"id": "fps", "group": "FPS", "name": "Framerate", "unit": "fps", "value": 1000.0 / mean},
            {"id": "frametime", "group": "FPS", "name": "Frametime", "unit": "ms", "value": mean}]


class Presents:
    """PresentMon's rows, by program: the last second of each one's frames."""

    def __init__(self):
        self._lock = threading.Lock()
        self._apps: dict[int, dict] = {}      # pid: {mode, seen (monotonic), frames: deque[(t ms, ms since last)]}
        self._columns: dict[str, int] | None = None

    def header(self, row: list[str]) -> None:
        need = ("ProcessID", "PresentMode", "TimeInMs", "MsBetweenPresents")
        if not all(c in row for c in need):
            raise ValueError(f"PresentMon's output has no {', '.join(c for c in need if c not in row)}")
        self._columns = {c: row.index(c) for c in need}

    def add(self, row: list[str], now: float | None = None) -> None:
        c = self._columns
        if c is None or len(row) <= max(c.values()):
            return
        try:
            pid, t, between = int(row[c["ProcessID"]]), float(row[c["TimeInMs"]]), float(row[c["MsBetweenPresents"]])
        except ValueError:          # "NA": a program's first frame
            return
        if between <= 0:
            return
        now = time.monotonic() if now is None else now
        with self._lock:
            app = self._apps.setdefault(pid, {"frames": deque()})
            app["mode"], app["seen"] = row[c["PresentMode"]], now
            frames = app["frames"]
            frames.append((t, between))
            while frames and frames[0][0] <= t - WINDOW_MS:
                frames.popleft()

    def readings(self, foreground: int, now: float | None = None) -> list[dict]:
        """The game's FPS: the fullscreen one (presenting in a Hardware flip mode) with the
        most frames, else the window in front if it presents (a windowed game)."""
        now = time.monotonic() if now is None else now
        with self._lock:
            for pid in [p for p, a in self._apps.items() if now - a["seen"] > STALE_S]:
                del self._apps[pid]
            apps = {p: (a["mode"], [b for _, b in a["frames"]]) for p, a in self._apps.items()}
        full = [(len(f), p) for p, (mode, f) in apps.items() if mode.startswith("Hardware")]
        pid = max(full)[1] if full else foreground if foreground in apps else None
        return _fps(apps[pid][1]) if pid is not None else []


def _foreground_pid() -> int:
    u32 = ctypes.WinDLL("user32")
    u32.GetForegroundWindow.restype = wintypes.HWND
    u32.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
    pid = wintypes.DWORD()
    hwnd = u32.GetForegroundWindow()
    if hwnd:
        u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def _kill_with_us(proc: subprocess.Popen) -> None:
    """A job object that ends the process when ours ends (its handle closed then): no
    PresentMon left running after the helper."""
    class Limits(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                    ("SchedulingClass", wintypes.DWORD)]

    class Extended(ctypes.Structure):
        _fields_ = [("Basic", Limits), ("Io", ctypes.c_uint64 * 6), ("ProcessMemoryLimit", ctypes.c_size_t),
                    ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                    ("PeakJobMemoryUsed", ctypes.c_size_t)]
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateJobObjectW.restype = wintypes.HANDLE
    k32.CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
    k32.SetInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
    k32.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
    job = k32.CreateJobObjectW(None, None)
    info = Extended()
    info.Basic.LimitFlags = 0x2000            # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if not (job and k32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info))   # Extended limits
            and k32.AssignProcessToJobObject(job, int(proc._handle))):
        log.warning("PresentMon is not tied to the helper (error %s): it may outlive it", ctypes.get_last_error())
    _JOBS.append(job)           # its handle kept open while we live


_JOBS: list = []


class PresentMon:
    """PresentMon running, its CSV read in a thread of its own."""

    def __init__(self, exe: Path = PRESENTMON):
        self.exe = exe
        self.presents = Presents()
        self._proc: subprocess.Popen | None = None
        self._error = ""
        self._started = 0.0

    def _start(self) -> None:
        self.presents = Presents()
        self._proc = subprocess.Popen([str(self.exe), *PRESENTMON_ARGS], stdout=subprocess.PIPE,
                                      stderr=subprocess.PIPE, stdin=subprocess.DEVNULL, text=True,
                                      encoding="utf-8", errors="replace", creationflags=0x08000000)   # no window
        _kill_with_us(self._proc)
        threading.Thread(target=self._read, args=(self._proc, self.presents), name="presentmon", daemon=True).start()

    def _read(self, proc: subprocess.Popen, presents: Presents) -> None:
        rows = csv.reader(proc.stdout)
        try:
            presents.header(next(rows))
            for row in rows:
                presents.add(row)
        except StopIteration:
            pass
        except Exception as e:
            self._error = str(e)
            proc.kill()
        proc.wait()
        if not self._error:
            err = (proc.stderr.read() or "").strip().splitlines()
            self._error = err[-1] if err else f"it ended (code {proc.returncode})"
        log.warning("PresentMon: %s", self._error)

    def sensors(self) -> tuple[list[dict], list[str]]:
        """The FPS, or why there is none (PresentMon missing, or it ended: started again a
        minute after its last start)."""
        if not self.exe.is_file():
            return [], [f"PresentMon is missing: {self.exe}"]
        if self._proc is None or (self._proc.poll() is not None and time.monotonic() - self._started > RETRY_S):
            self._error, self._started = "", time.monotonic()
            self._start()
        elif self._proc.poll() is not None:
            return [], [f"PresentMon: {self._error or 'it ended'}"]
        return self.presents.readings(_foreground_pid()), []


class Helper:
    """PresentMon, read by the admin helper."""
    title = "FPS"
    fps = True

    def __init__(self, helper):
        self.helper = helper

    def read(self) -> tuple[list[dict], list[str]]:
        if not self.helper.running:
            return [], ["FPS: only when CyanManager runs as administrator (the tray: Start as administrator)"]
        return self.helper.call("sensors")
