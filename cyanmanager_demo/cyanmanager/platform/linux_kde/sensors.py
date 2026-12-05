"""The hardware monitor's Linux sensors: the integrated Intel GPU, and a game's FPS from
MangoHud (the NVIDIA card is NVML's, the rest psutil's: common/sensors.py).

  clock   the driver's actual frequency (gt_act_freq_mhz): 0 while it sleeps
  usage   how busy its busiest engine (render, copy, video...) was since the last reading:
          the GPU time Linux counts for each program in /proc/<pid>/fdinfo, added up as
          intel_gpu_top and nvtop do. Only processes we may look into count: ours (those
          with special rights, as KWin, do not let us; root's neither)

Finding which programs have the GPU open means looking at every open file of every process
(~35 ms): at each reading only the processes new since the last one are looked into; all of
them again every RESCAN seconds (a program that opens the GPU after it started).
"""
from __future__ import annotations

import os
import re
import time
from pathlib import Path

RESCAN = 60.0
ENGINE = re.compile(r"^drm-engine-([\w-]+):\s+(\d+) ns$", re.M)
CAPACITY = re.compile(r"^drm-engine-capacity-([\w-]+):\s+(\d+)$", re.M)


def _field(text: str, key: str) -> str | None:
    m = re.search(rf"^{key}:\s+(\S+)$", text, re.M)
    return m.group(1) if m else None


class IntelGpuSensors:
    title = "Intel GPU"

    def __init__(self, sys_root: str = "/sys", proc_root: str = "/proc"):
        self.sys, self.proc = Path(sys_root), Path(proc_root)
        self.gpus = self._find()             # [(card name, PCI address, driver)]
        self._fds: dict[str, list[str]] = {}       # pid -> its fds on a GPU (none: looked, none)
        self._scanned = 0.0
        self._last: tuple[float, dict] | None = None     # time, {(pdev, client): {engine: ns}}

    def _find(self) -> list[tuple[str, str, str]]:
        out = []
        for card in sorted((self.sys / "class" / "drm").glob("card[0-9]*")):
            if "-" in card.name:
                continue                     # a connector (card1-HDMI-A-1), not a card
            driver = (card / "device" / "driver").resolve().name
            if driver in ("i915", "xe"):
                out.append((card.name, (card / "device").resolve().name, driver))
        return out

    def _gpu_fds(self, pid: str) -> list[str]:
        """Its files open on a GPU (none if we may not look into it)."""
        out = []
        try:
            for fd in os.listdir(self.proc / pid / "fd"):
                try:
                    if os.readlink(self.proc / pid / "fd" / fd).startswith("/dev/dri/"):
                        out.append(fd)
                except OSError:
                    pass
        except OSError:                  # gone, or not ours to look into
            pass
        return out

    def _scan(self) -> None:
        """The processes with a GPU open: the new ones, or all every RESCAN seconds."""
        pids = {p for p in os.listdir(self.proc) if p.isdigit()}
        everyone = time.monotonic() - self._scanned > RESCAN
        if everyone:
            self._scanned = time.monotonic()
        self._fds = {pid: (self._gpu_fds(pid) if everyone or pid not in self._fds else self._fds[pid])
                     for pid in pids}

    def _busy(self) -> tuple[dict, dict]:
        """{(pdev, client id): {engine: ns}}, and each engine's count of units, per pdev."""
        self._scan()
        clients: dict = {}
        capacity: dict = {}
        for pid, fd in ((pid, fd) for pid, fds in self._fds.items() for fd in fds):
            try:
                text = (self.proc / pid / "fdinfo" / fd).read_text()
            except OSError:
                continue
            pdev, client = _field(text, "drm-pdev"), _field(text, "drm-client-id")
            if pdev is None or client is None:
                continue
            # one client, open in several processes (a fork, a passed fd): counted once
            clients[(pdev, client)] = {e: int(ns) for e, ns in ENGINE.findall(text)}
            capacity.setdefault(pdev, {}).update({e: int(n) for e, n in CAPACITY.findall(text)})
        return clients, capacity

    def read(self) -> tuple[list[dict], list[str]]:
        if not self.gpus:
            return [], []
        out, notes = [], []
        now = time.monotonic()
        clients, capacity = self._busy()
        last, self._last = self._last, (now, clients)
        many = len(self.gpus) > 1
        for card, pdev, driver in self.gpus:
            name = f"Intel GPU {card[4:]}" if many else "Intel GPU"
            if driver == "xe":
                notes.append(f"{name}: the xe driver is not read yet")
                continue
            try:
                mhz = float((self.sys / "class" / "drm" / card / "gt_act_freq_mhz").read_text())
                out.append({"id": f"intel:{pdev}:clock", "group": "GPU", "name": f"{name} clock",
                            "unit": "MHz", "value": mhz})
            except (OSError, ValueError):
                pass
            if last is None:
                continue                     # usage: since the last reading
            dt = (now - last[0]) * 1e9
            engines: dict[str, int] = {}
            for (dev, client), busy in clients.items():
                before = last[1].get((dev, client))
                if dev != pdev or before is None:
                    continue                 # a new client: counted from the next reading
                for e, ns in busy.items():
                    engines[e] = engines.get(e, 0) + max(0, ns - before.get(e, ns))
            cap = capacity.get(pdev, {})
            load = max((ns / dt / cap.get(e, 1) * 100 for e, ns in engines.items()), default=0.0)
            out.append({"id": f"intel:{pdev}:load", "group": "GPU", "name": f"{name} usage",
                        "unit": "%", "value": min(100.0, load)})
        return out, notes


# ---------------------------------------------------------------- a game's FPS, from MangoHud

MANGOHUD_LOGS = Path.home() / ".cache" / "cyanmanager" / "mangohud"
MANGOHUD_CONF = Path.home() / ".config" / "MangoHud" / "MangoHud.conf"
CONF = """# Written by CyanManager's hardware monitor: MangoHud logs each game's FPS to a file it
# reads (Linux has no RivaTuner to ask). Every game started with MangoHud (Steam launch
# option `mangohud %command%`) logs, from its start.
output_folder={folder}
autostart_log=1
# a row every half second: about 1 MB an hour of play (CyanManager keeps only the last game's)
log_interval=500
log_versioning=0
# no overlay: drawn fully transparent. (`no_display` would be the way, but MangoHud 0.8.3 then
# does not log: fixed in 0.8.5.)
alpha=0
background_alpha=0
"""


class MangoHudFps:
    """The FPS and frametime of the last game started with MangoHud, from its log's last row:
    what it says, kept when the game ends (its last values). The logs before the last one,
    and MangoHud's summaries, are deleted: one game's log at most is kept."""
    title = "MangoHud"

    def __init__(self, folder: Path = MANGOHUD_LOGS, conf: Path = MANGOHUD_CONF):
        self.folder, self.conf = folder, conf
        self._set_up = False
        self._columns: tuple[Path, int, int] | None = None     # the log, its fps and frametime columns

    def _set_up_mangohud(self) -> list[str]:
        """MangoHud's own config, written if there is none; one of the user's is left as it is."""
        self._set_up = True
        self.folder.mkdir(parents=True, exist_ok=True)
        if not self.conf.exists():
            self.conf.parent.mkdir(parents=True, exist_ok=True)
            self.conf.write_text(CONF.format(folder=self.folder))
            return []
        if f"output_folder={self.folder}" not in self.conf.read_text(errors="replace"):
            return [f"MangoHud: {self.conf} is not CyanManager's (it logs elsewhere, or not): no FPS"]
        return []

    def read(self) -> tuple[list[dict], list[str]]:
        notes = [] if self._set_up else self._set_up_mangohud()
        logs = []
        for p in self.folder.glob("*.csv"):
            if p.name.endswith("_summary.csv"):
                p.unlink(missing_ok=True)        # written as a game ends: not read
            else:
                try:
                    logs.append((p.stat().st_mtime, p))
                except OSError:
                    pass
        if not logs:
            return [], notes                     # no game started with MangoHud yet
        logs.sort()
        for _, old in logs[:-1]:
            old.unlink(missing_ok=True)          # a game still writing one keeps it open: fine
        log = logs[-1][1]
        row = self._last_row(log)
        if row is None:
            return [], notes
        fps, frametime = row
        return [{"id": "fps", "group": "FPS", "name": "Framerate", "unit": "fps", "value": fps},
                {"id": "frametime", "group": "FPS", "name": "Frametime", "unit": "ms", "value": frametime}], notes

    def _last_row(self, log: Path) -> tuple[float, float] | None:
        try:
            with log.open("rb") as f:
                if self._columns is None or self._columns[0] != log:
                    head = f.read(4096).decode(errors="replace").splitlines()
                    names = next((l.split(",") for l in head if l.startswith("fps,")), None)
                    if names is None or "frametime" not in names:
                        return None              # its header not written yet
                    self._columns = (log, names.index("fps"), names.index("frametime"))
                f.seek(0, os.SEEK_END)
                f.seek(max(0, f.tell() - 1024))
                lines = f.read().decode(errors="replace").splitlines()
        except OSError:
            return None
        _, i, j = self._columns
        for line in reversed(lines):             # the last whole row (the very last may be half written)
            cells = line.split(",")
            try:
                return float(cells[i]), float(cells[j])
            except (IndexError, ValueError):
                continue
        return None
