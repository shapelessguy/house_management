"""This server's CPU, memory, network, disks (reads and writes) and filesystems' space, from
/proc and /sys, for GET /api/system/stats (api/routers/system.py) -- what CyanManager's
hardware monitor shows of cyanserver (CyanManager/plugins/cyanserver.py).

Rates (CPU %, bytes a second) are counted between two readings: each answer is against the
reading before it, whoever asked for it. Answers closer than FRESH seconds share one reading,
so two clients polling at once don't make each other's windows tiny. The very first answer
has no rates yet (nothing to count from).

Each sensor: {"id", "group", "name", "unit", "value"}, the hardware monitor's own shape.
"""
from __future__ import annotations

import os
import re
import threading
import time
from pathlib import Path

FRESH = 1.0         # seconds an answer is served again rather than read anew

# interfaces that are not a link of the server's own (Docker's, containers', bridges)
VIRTUAL = re.compile(r"^(lo|veth|docker|br-|virbr|vnet|cni|flannel|tap)")
# whole disks, not partitions or loop devices: sda, vdb, nvme0n1, mmcblk0
DISK = re.compile(r"^(sd[a-z]+|vd[a-z]+|xvd[a-z]+|hd[a-z]+|nvme\d+n\d+|mmcblk\d+)$")

_lock = threading.Lock()
_before: dict = {}              # each counter at the last reading: CPU (busy, total), else (count, time)
_last: tuple[float, list] | None = None     # (when, sensors) of the last answer


def stats() -> dict:
    global _last
    with _lock:
        now = time.monotonic()
        if _last is None or now - _last[0] >= FRESH:
            _last = (now, _read(now))
        return {"sensors": _last[1]}


def _lines(path: str) -> list[str]:
    try:
        return Path(path).read_text().splitlines()
    except OSError:
        return []


def _rate(key, count, now):
    """Per second since the last reading (None the first time, or if the counter restarted)."""
    last = _before.get(key)
    _before[key] = (count, now)
    if last is None or count < last[0] or now <= last[1]:
        return None
    return (count - last[0]) / (now - last[1])


def _read(now: float) -> list[dict]:
    out: list[dict] = []

    def add(id, group, name, unit, value):
        if value is not None:
            out.append({"id": id, "group": group, "name": name, "unit": unit, "value": value})

    # CPU: the share of time not idle since the last reading
    for line in _lines("/proc/stat"):
        if not line.startswith("cpu"):
            continue
        f = line.split()
        t = [int(x) for x in f[1:9]]                # user nice system idle iowait irq softirq steal
        total, busy = sum(t), sum(t) - t[3] - t[4]
        last = _before.get(f[0])
        _before[f[0]] = (busy, total)
        if last is None or total == last[1]:
            continue
        load = 100.0 * (busy - last[0]) / (total - last[1])
        if f[0] == "cpu":
            out.insert(0, {"id": "cpu:load", "group": "CPU", "name": "CPU usage", "unit": "%", "value": load})
        else:
            n = int(f[0][3:])
            add(f"cpu:load:{n}", "CPU", f"CPU{n + 1} usage", "%", load)
    for line in _lines("/proc/loadavg")[:1]:        # 0.52 0.58 0.59 1/389 12345
        add("cpu:loadavg", "CPU", "Load average (1 min)", "", float(line.split()[0]))

    mem = {}
    for line in _lines("/proc/meminfo"):
        key, _, value = line.partition(":")
        if key in ("MemTotal", "MemAvailable", "SwapTotal", "SwapFree"):
            mem[key] = int(value.split()[0]) * 1024
    if mem.get("MemTotal"):
        used = mem["MemTotal"] - mem.get("MemAvailable", 0)
        add("mem:load", "Memory", "Memory usage", "%", 100.0 * used / mem["MemTotal"])
        add("mem:used", "Memory", "Memory used", "B", used)
    if mem.get("SwapTotal"):
        add("mem:swap", "Memory", "Swap used", "B", mem["SwapTotal"] - mem.get("SwapFree", 0))

    # network: each of the server's own interfaces; the total, of the hardware ones only (a
    # VPN's bytes go through one of them too)
    hardware = {p.parent.name for p in Path("/sys/class/net").glob("*/device")}
    down = up = 0.0
    counted = False
    for line in _lines("/proc/net/dev")[2:]:
        name, _, counters = line.partition(":")
        name, f = name.strip(), counters.split()
        if VIRTUAL.match(name) or len(f) < 9:
            continue
        rx, tx = _rate(f"net:{name}:rx", int(f[0]), now), _rate(f"net:{name}:tx", int(f[8]), now)
        add(f"net:{name}:down", "Network", f"{name} download", "B/s", rx)
        add(f"net:{name}:up", "Network", f"{name} upload", "B/s", tx)
        if name in hardware and rx is not None and tx is not None:
            down, up, counted = down + rx, up + tx, True
    if counted:
        add("net:down", "Network", "Download", "B/s", down)
        add("net:up", "Network", "Upload", "B/s", up)

    # disks: reads and writes of each whole disk (sectors of 512 bytes), and of them all
    reads = writes = 0.0
    counted = False
    for line in _lines("/proc/diskstats"):
        f = line.split()
        if len(f) < 10 or not DISK.match(f[2]):
            continue
        r, w = _rate(f"disk:{f[2]}:r", int(f[5]) * 512, now), _rate(f"disk:{f[2]}:w", int(f[9]) * 512, now)
        add(f"disk:{f[2]}:read", "Disk", f"{f[2]} read", "B/s", r)
        add(f"disk:{f[2]}:write", "Disk", f"{f[2]} write", "B/s", w)
        if r is not None and w is not None:
            reads, writes, counted = reads + r, writes + w, True
    if counted:
        add("disk:read", "Disk", "Disk read", "B/s", reads)
        add("disk:write", "Disk", "Disk write", "B/s", writes)

    # space: each filesystem on a disk (/dev/...), once per mount point
    seen = set()
    for line in _lines("/proc/self/mounts"):
        f = line.split()
        if len(f) < 3 or not f[0].startswith("/dev/") or f[0].startswith("/dev/loop"):
            continue
        mount = f[1].replace("\\040", " ")
        if mount in seen:
            continue
        seen.add(mount)
        try:
            s = os.statvfs(mount)
        except OSError:
            continue
        size, free = s.f_blocks * s.f_frsize, s.f_bavail * s.f_frsize
        used = (s.f_blocks - s.f_bfree) * s.f_frsize
        add(f"fs:{mount}:usage", "Disk", f"{mount} usage", "%", 100.0 * used / (used + free) if used + free else 0.0)
        add(f"fs:{mount}:used", "Disk", f"{mount} used", "B", used)
        add(f"fs:{mount}:free", "Disk", f"{mount} free", "B", free)
        add(f"fs:{mount}:size", "Disk", f"{mount} size", "B", size)
    return out
