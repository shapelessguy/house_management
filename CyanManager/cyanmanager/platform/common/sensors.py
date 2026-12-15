"""Sensors for the hardware monitor that read the same way on several OSes: psutil (CPU,
memory, network, disks; temperatures and fans where psutil has them) and NVIDIA's NVML (the
GPU). A platform puts together the ones it uses (Combined).
"""
from __future__ import annotations

import logging
import time
from typing import Any, Protocol

import psutil

log = logging.getLogger(__name__)

# the chips psutil names a temperature by, and the group they go in (others: "Board")
CHIP_GROUPS = {
    "coretemp": "CPU", "k10temp": "CPU", "zenpower": "CPU", "cpu_thermal": "CPU", "cpu-thermal": "CPU",
    "amdgpu": "GPU", "radeon": "GPU", "nouveau": "GPU", "i915": "GPU", "xe": "GPU",
    "nvme": "Disk", "drivetemp": "Disk",
    "r8169": "Network", "iwlwifi": "Network", "mt7921": "Network",
}


# a GPU's temperature chip, and whose GPU it is (the integrated one or the card)
GPU_MAKERS = {"amdgpu": "AMD GPU", "radeon": "AMD GPU", "nouveau": "NVIDIA GPU", "i915": "Intel GPU", "xe": "Intel GPU"}


def gpu_name(full: str) -> str:
    """Short, saying whose: "NVIDIA GeForce RTX 4070 SUPER" -> "NVIDIA RTX 4070 SUPER"."""
    return " ".join(w for w in full.split() if w not in ("GeForce", "Graphics", "(R)", "(TM)")) or full


def _reading(id: str, group: str, name: str, unit: str, value: Any) -> dict:
    return {"id": id, "group": group, "name": name, "unit": unit, "value": float(value)}


class Source(Protocol):
    def read(self) -> tuple[list[dict], list[str]]: ...


class Combined:
    """Several sources as one backend: one that fails says so, the others are still read."""

    def __init__(self, *sources: Source):
        self.sources = sources

    def read(self, fps: bool = True) -> tuple[list[dict], list[str]]:
        """`fps` False: the framerate's sources (their `fps` True) are not read at all."""
        readings, notes = [], []
        for s in self.sources:
            if not fps and getattr(s, "fps", False):
                continue
            try:
                r, n = s.read()
            except Exception as e:
                log.debug("sensors: %s failed", type(s).__name__, exc_info=True)
                r, n = [], [f"{getattr(s, 'title', type(s).__name__)}: {e}"]
            readings += r
            notes += n
        return readings, notes


class PsutilSensors:
    title = "System"

    def __init__(self, temperatures: bool = True):
        self.temperatures = temperatures and hasattr(psutil, "sensors_temperatures")
        self._last: tuple[float, dict, Any] | None = None     # time, network counters, disk counters
        psutil.cpu_percent(percpu=True)       # its first answer is since now: the next is since this

    def read(self) -> tuple[list[dict], list[str]]:
        out: list[dict] = []
        cores = psutil.cpu_percent(percpu=True)
        if cores:
            out.append(_reading("cpu:load", "CPU", "CPU usage", "%", sum(cores) / len(cores)))
            out += [_reading(f"cpu:load:{i}", "CPU", f"CPU{i + 1} usage", "%", v) for i, v in enumerate(cores)]
        freq = psutil.cpu_freq()
        if freq and freq.current:
            out.append(_reading("cpu:clock", "CPU", "CPU clock", "MHz", freq.current))
        mem, swap = psutil.virtual_memory(), psutil.swap_memory()
        out.append(_reading("mem:load", "Memory", "Memory usage", "%", mem.percent))
        out.append(_reading("mem:used", "Memory", "Memory used", "B", mem.total - mem.available))
        if swap.total:
            out.append(_reading("mem:swap", "Memory", "Swap used", "B", swap.used))
        out += self._rates()
        if self.temperatures:
            out += self._temperatures()
        if hasattr(psutil, "sensors_fans"):
            for chip, fans in (psutil.sensors_fans() or {}).items():
                out += [_reading(f"fan:{chip}:{i}", "Board", f.label or f"{chip} fan {i + 1}", "RPM", f.current)
                        for i, f in enumerate(fans)]
        return out, []

    def _rates(self) -> list[dict]:
        """Network up and down, disks' reads and writes: since the last reading."""
        now = time.monotonic()
        nics = {n: c for n, c in (psutil.net_io_counters(pernic=True) or {}).items()
                if n != "lo" and "loopback" not in n.casefold()}
        disk = psutil.disk_io_counters()
        last, self._last = self._last, (now, nics, disk)
        if last is None:
            return []
        dt = max(now - last[0], 1e-3)
        out: list[dict] = []
        down = up = 0.0
        for n, c in nics.items():
            before = last[1].get(n)
            if before is None:
                continue
            d, u = max(0, c.bytes_recv - before.bytes_recv) / dt, max(0, c.bytes_sent - before.bytes_sent) / dt
            down, up = down + d, up + u
            out += [_reading(f"net:{n}:down", "Network", f"{n} download", "B/s", d),
                    _reading(f"net:{n}:up", "Network", f"{n} upload", "B/s", u)]
        out[:0] = [_reading("net:down", "Network", "Download", "B/s", down),
                   _reading("net:up", "Network", "Upload", "B/s", up)]
        if disk is not None and last[2] is not None:
            out += [_reading("disk:read", "Disk", "Disk read", "B/s", max(0, disk.read_bytes - last[2].read_bytes) / dt),
                    _reading("disk:write", "Disk", "Disk write", "B/s", max(0, disk.write_bytes - last[2].write_bytes) / dt)]
        return out

    def _temperatures(self) -> list[dict]:
        out = []
        for chip, temps in (psutil.sensors_temperatures() or {}).items():
            group = next((g for prefix, g in CHIP_GROUPS.items() if chip.startswith(prefix)), "Board")
            for i, t in enumerate(temps):
                name = t.label or f"{chip} {i + 1}"
                if group == "CPU" and t.label:
                    name = "CPU " + t.label.replace("Package id 0", "package").replace("Tctl", "package")
                elif group == "GPU":
                    maker = next((m for prefix, m in GPU_MAKERS.items() if chip.startswith(prefix)), "GPU")
                    name = f"{maker} {t.label or ''}".strip()
                out.append(_reading(f"temp:{chip}:{i}", group, f"{name} temperature" if group != "CPU" else name,
                                    "°C", t.current))
        return out


def _text(v) -> str:
    return v.decode(errors="replace") if isinstance(v, bytes) else str(v)


class NvmlSensors:
    """NVIDIA's GPUs, through their driver's NVML (nvidia-ml-py)."""
    title = "NVIDIA GPU"

    def __init__(self):
        self._nvml = None
        self._gpus: list = []
        self._names: list[str] = []
        self._error = ""

    def _open(self) -> bool:
        if self._nvml is not None:
            return True
        try:
            import pynvml
        except ImportError:
            self._error = "nvidia-ml-py is not installed"
            return False
        try:
            pynvml.nvmlInit()
        except pynvml.NVMLError as e:       # no NVIDIA driver: no NVIDIA GPU here, nothing to say
            if isinstance(e, (pynvml.NVMLError_LibraryNotFound, pynvml.NVMLError_DriverNotLoaded)):
                self._error = None
            else:
                self._error = str(e)
            return False
        self._nvml = pynvml
        self._gpus = [pynvml.nvmlDeviceGetHandleByIndex(i) for i in range(pynvml.nvmlDeviceGetCount())]
        names = [gpu_name(_text(pynvml.nvmlDeviceGetName(h))) for h in self._gpus]
        # two of the same card: numbered
        self._names = [f"{n} #{names[:i].count(n) + 1}" if names.count(n) > 1 else n for i, n in enumerate(names)]
        return True

    def read(self) -> tuple[list[dict], list[str]]:
        if self._error is None:
            return [], []
        if not self._open():
            return [], [f"{self.title}: {self._error}"]
        n, out = self._nvml, []
        for i, h in enumerate(self._gpus):
            gpu = self._names[i]

            def add(key, name, unit, get):
                try:
                    out.append(_reading(f"nvml:{i}:{key}", "GPU", f"{gpu} {name}", unit, get()))
                except n.NVMLError_NotSupported:
                    pass
            util = n.nvmlDeviceGetUtilizationRates(h)
            out.append(_reading(f"nvml:{i}:load", "GPU", f"{gpu} usage", "%", util.gpu))
            out.append(_reading(f"nvml:{i}:memload", "GPU", f"{gpu} memory controller", "%", util.memory))
            add("temp", "temperature", "°C", lambda: n.nvmlDeviceGetTemperature(h, n.NVML_TEMPERATURE_GPU))
            add("vram", "memory used", "B", lambda: n.nvmlDeviceGetMemoryInfo(h).used)
            add("clock", "core clock", "MHz", lambda: n.nvmlDeviceGetClockInfo(h, n.NVML_CLOCK_GRAPHICS))
            add("memclock", "memory clock", "MHz", lambda: n.nvmlDeviceGetClockInfo(h, n.NVML_CLOCK_MEM))
            add("power", "power", "W", lambda: n.nvmlDeviceGetPowerUsage(h) / 1000)
            add("fan", "fan", "%", lambda: n.nvmlDeviceGetFanSpeed(h))
        return out, []
