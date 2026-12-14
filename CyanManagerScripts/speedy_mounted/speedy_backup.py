"""SPEEDY backup: the chosen folders and files of this PC mirrored onto the SPEEDY SSD.

On SPEEDY (btrfs, mounted at /mnt/SPEEDY):
    backup/                  a subvolume owned by the user: the mirror
        linux/<full path>    each chosen folder or file, at its own path (/home/x/Documents ->
                             backup/linux/home/x/Documents)
    snapshots/<date>         a read-only snapshot of backup/ after each backup: older versions
                             of files, unchanged files taking no extra space
`prepare_command()` makes both, as root, once.

The copying is rsync's (-rlpt: folders, links, permissions, times; quick check by size and
modification time). plan() is a dry run: what a backup would do, per chosen path: files
new on SPEEDY, files that differ (overwritten), files gone from the PC (removed). run() then
copies; overwriting and removing only when the user allowed it for that path.

A path is "available" when it can be read now: one under a mount point of /etc/fstab that is
not mounted (/mnt/EARTH, noauto) is not, rather than an empty folder whose mirror would be
removed.

The chosen paths are in CONFIG, per OS.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import trigger

OS_KEY = "windows" if sys.platform.startswith("win") else "linux"
ROOT = Path(trigger.MOUNT_POINT)
BACKUP = ROOT / "backup"
SNAPSHOTS = ROOT / "snapshots"
CONFIG = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "speedy_backup" / "config.json"

RSYNC = ["rsync", "-rlpt", "--mkpath"]
ENV = {**os.environ, "LC_ALL": "C"}
ASKPASS = "/usr/bin/ksshaskpass"


# ------------------------------------------------------------------ settings

def load_config() -> dict:
    cfg = {"entries": {}, "last": {}}
    try:
        cfg.update(json.loads(CONFIG.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        pass
    return cfg


def save_config(cfg: dict) -> None:
    CONFIG.parent.mkdir(parents=True, exist_ok=True)
    tmp = CONFIG.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(CONFIG)


def entries(cfg: dict) -> list[str]:
    return list(cfg["entries"].get(OS_KEY, []))


def set_entries(cfg: dict, paths: list[str]) -> None:
    cfg["entries"][OS_KEY] = sorted(dict.fromkeys(paths))


def dest_for(path: str) -> Path:
    return BACKUP / OS_KEY / path.lstrip("/")


# ------------------------------------------------------------------ is it there?

@dataclass
class Avail:
    ok: bool
    why: str = ""          # not ok: what is wrong
    kind: str = ""         # ok: "dir" or "file"


def _unescape(s: str) -> str:
    return re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), s)


def _fstab() -> list[tuple[str, list[str]]]:
    out = []
    try:
        for line in Path("/etc/fstab").read_text().splitlines():
            f = line.split()
            if len(f) >= 4 and not f[0].startswith("#"):
                out.append((_unescape(f[1]).rstrip("/") or "/", f[3].split(",")))
    except OSError:
        pass
    return out


def _mounted() -> set[str]:
    try:
        return {_unescape(l.split()[4]) for l in Path("/proc/self/mountinfo").read_text().splitlines()}
    except OSError:
        return set()


def availability(path: str) -> Avail:
    p = os.path.abspath(path)
    if p == str(ROOT) or p.startswith(str(ROOT) + "/"):
        return Avail(False, "on SPEEDY itself")
    best = None
    for mp, opts in _fstab():
        if mp != "/" and (p == mp or p.startswith(mp + "/")) and (best is None or len(mp) > len(best[0])):
            best = (mp, opts)
    if best and best[0] not in _mounted() and "x-systemd.automount" not in best[1]:
        return Avail(False, f"{best[0]} is not mounted")
    if os.path.isdir(p):
        kind = "dir"
    elif os.path.isfile(p) or os.path.islink(p):
        kind = "file"
    else:
        return Avail(False, "not found")
    if not os.access(p, os.R_OK | (os.X_OK if kind == "dir" else 0)):
        return Avail(False, "not readable")
    return Avail(True, kind=kind)


def availability_timed(path: str, timeout: float = 5.0) -> Avail:
    """availability(), giving up after timeout (a network share that does not answer)."""
    box: list[Avail] = []
    t = threading.Thread(target=lambda: box.append(availability(path)), daemon=True)
    t.start()
    t.join(timeout)
    return box[0] if box else Avail(False, "not answering")


# ------------------------------------------------------------------ SPEEDY

def speedy_mounted() -> bool:
    return trigger.mounted() is not None


def prepared() -> bool:
    """backup/ is there as a subvolume (inode 256) this user can write to."""
    try:
        return os.stat(BACKUP).st_ino == 256 and os.access(BACKUP, os.W_OK) and os.access(SNAPSHOTS, os.W_OK)
    except OSError:
        return False


def prepare() -> tuple[bool, str]:
    """Make backup/ (a subvolume) and snapshots/ on SPEEDY, owned by this user: as root,
    through sudo (the FIDO key; its askpass dialog if the key is not touched)."""
    script = (f"[ -e '{BACKUP}' ] || btrfs subvolume create '{BACKUP}'; mkdir -p '{SNAPSHOTS}' && "
              f"chown {os.getuid()}:{os.getgid()} '{BACKUP}' '{SNAPSHOTS}'")
    r = subprocess.run(["sudo", "-A", "--", "sh", "-c", script], stdin=subprocess.DEVNULL, capture_output=True,
                       text=True, env={**os.environ, "SUDO_ASKPASS": ASKPASS})
    said = [l for l in (r.stderr or r.stdout).strip().splitlines() if "touch the FIDO" not in l]
    return r.returncode == 0, said[-1] if said else ""


def snapshots() -> list[str]:
    try:
        return sorted(p.name for p in SNAPSHOTS.iterdir() if p.is_dir())
    except OSError:
        return []


def snapshot() -> tuple[bool, str]:
    name = time.strftime("%Y-%m-%d_%H-%M-%S")
    r = subprocess.run(["btrfs", "subvolume", "snapshot", "-r", str(BACKUP), str(SNAPSHOTS / name)],
                       capture_output=True, text=True, env=ENV)
    if r.returncode == 0:
        return True, name
    return False, ((r.stderr or r.stdout).strip().splitlines() or [f"btrfs failed ({r.returncode})"])[-1]


def space() -> tuple[int, int] | None:
    """(free, total) bytes on SPEEDY."""
    try:
        s = os.statvfs(ROOT)
        return s.f_bavail * s.f_frsize, s.f_blocks * s.f_frsize
    except OSError:
        return None


def holders() -> str:
    """Who keeps SPEEDY busy: "kwrite (pid 123), bash (pid 456)" (this user's programs)."""
    r = subprocess.run(["lsof", "-w", "-F", "pc", str(ROOT)], capture_output=True, text=True)
    found, pid = [], ""
    for line in r.stdout.splitlines():
        if line.startswith("p"):
            pid = line[1:]
        elif line.startswith("c") and pid:
            found.append(f"{line[1:]} (pid {pid})")
            pid = ""
    return ", ".join(dict.fromkeys(found))


def unmount() -> tuple[bool, str]:
    """Unmount SPEEDY and power it off, ready to unplug: through udisks, as Dolphin's "Safely
    remove" (no prompt: /etc/polkit-1/rules.d/49-speedy-unmount.rules)."""
    m = trigger.mounted()
    if m is None:
        return True, "SPEEDY was not mounted"
    r = subprocess.run(["udisksctl", "unmount", "--no-user-interaction", "-b", m["device"]],
                       capture_output=True, text=True, env=ENV)
    if r.returncode != 0:
        said = (r.stderr or r.stdout).strip().splitlines()[-1:] or ["?"]
        who = holders()
        if who or "busy" in said[0].lower():
            return False, f"SPEEDY is in use{': ' + who if who else ''}. Close it and try again."
        return False, said[0]
    p = subprocess.run(["udisksctl", "power-off", "--no-user-interaction", "-b", m["device"]],
                       capture_output=True, text=True, env=ENV)
    if p.returncode != 0:
        return True, "Unmounted (not powered off: wait a moment before unplugging)."
    return True, "Unmounted: SPEEDY can be unplugged."


# ------------------------------------------------------------------ plan and run

@dataclass
class Plan:
    path: str
    kind: str
    files: int = 0              # files in the source
    size: int = 0               # their bytes
    new: int = 0
    new_bytes: int = 0
    overwrite: int = 0
    overwrite_bytes: int = 0
    remove: int = 0
    error: str = ""
    # the files themselves, relative to the chosen folder: {"new"|"overwrite"|"remove": [(name, bytes)]}
    items: dict[str, list[tuple[str, int]]] = field(default_factory=lambda: {"new": [], "overwrite": [], "remove": []})

    @property
    def overwrite_pct(self) -> float:
        return 100.0 * self.overwrite / self.files if self.files else 0.0

    @property
    def remove_pct(self) -> float:
        on_speedy = self.files - self.new + self.remove
        return 100.0 * self.remove / on_speedy if on_speedy else 0.0

    @property
    def changes(self) -> int:
        return self.new + self.overwrite + self.remove


def _src_dst(path: str, kind: str) -> tuple[str, str]:
    if kind == "dir":
        return path.rstrip("/") + "/", str(dest_for(path)) + "/"
    return path, str(dest_for(path).parent) + "/"


def _num(s: str) -> int:
    return int(s.replace(",", ""))


def parse_dry_run(out: str, pl: Plan) -> Plan:
    for line in out.splitlines():
        if line.startswith("*deleting"):
            name = line.split("|", 2)[-1] if "|" in line else line[len("*deleting"):].strip()
            if not name.endswith("/"):
                pl.remove += 1
                pl.items["remove"].append((name, 0))
            continue
        if m := re.match(r"Number of files: ([\d,]+)(?: \(reg: ([\d,]+))?", line):
            pl.files = _num(m.group(2) or m.group(1))
            continue
        if m := re.match(r"Total file size: ([\d,]+) bytes", line):
            pl.size = _num(m.group(1))
            continue
        parts = line.split("|", 2)
        if len(parts) != 3 or len(parts[0]) < 3:
            continue
        i, length, name = parts
        if i[1] not in "fL" or i[0] not in "<>c":
            continue                         # folders; attribute changes only (".f..p...")
        n = int(length) if length.isdigit() else 0
        if "+++" in i:
            pl.new += 1; pl.new_bytes += n
            pl.items["new"].append((name, n))
        elif i[0] in "<>":                   # sent again: it differs (size or time)
            pl.overwrite += 1; pl.overwrite_bytes += n
            pl.items["overwrite"].append((name, n))
    return pl


def plan(path: str, kind: str) -> Plan:
    pl = Plan(path, kind)
    src, dst = _src_dst(path, kind)
    r = subprocess.run([*RSYNC, "--dry-run", "--delete", "--itemize-changes", "--out-format=%i|%l|%n", "--stats",
                        src, dst], capture_output=True, text=True, errors="replace", env=ENV)
    parse_dry_run(r.stdout, pl)
    if r.returncode not in (0, 23, 24):
        pl.error = (r.stderr.strip().splitlines() or [f"rsync failed ({r.returncode})"])[-1]
    elif r.returncode == 23:
        pl.error = "some files cannot be read"
    return pl


_running: subprocess.Popen | None = None      # the rsync copying now


def stop_running() -> None:
    p = _running
    if p is not None and p.poll() is None:
        p.terminate()


def file_paths(pl: Plan, name: str) -> tuple[Path, Path]:
    """A file of the plan (name as in pl.items): its path on the PC and on SPEEDY."""
    if pl.kind == "dir":
        return Path(pl.path) / name, dest_for(pl.path) / name
    return Path(pl.path), dest_for(pl.path)


@dataclass
class Outcome:
    path: str
    ok: bool
    text: str


def run(pl: Plan, overwrite: bool, remove: bool, progress: Callable[[int], None],
        cancelled: Callable[[], bool]) -> Outcome:
    """Copy one chosen path to SPEEDY. progress(bytes copied so far)."""
    src, dst = _src_dst(pl.path, pl.kind)
    cmd = [*RSYNC, "--info=progress2", "--no-inc-recursive", "--out-format="]
    if remove and pl.remove:
        cmd += ["--delete", f"--max-delete={pl.remove}"]     # no more than were shown
    if not overwrite:
        cmd.append("--ignore-existing")
    global _running
    p = _running = subprocess.Popen([*cmd, src, dst], stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=ENV)
    err: list[str] = []
    threading.Thread(target=lambda: err.extend(p.stderr.read().decode(errors="replace").splitlines()),
                     daemon=True).start()
    buf = b""
    while True:
        chunk = p.stdout.read1(4096) if hasattr(p.stdout, "read1") else p.stdout.read(4096)
        if not chunk:
            break
        buf += chunk
        *parts, buf = re.split(rb"[\r\n]", buf)
        for part in parts:
            if m := re.match(rb"\s*([\d,]+)\s+\d+%", part):
                progress(_num(m.group(1).decode()))
        if cancelled():
            p.terminate()
    code = p.wait()
    time.sleep(0.05)
    if cancelled():
        return Outcome(pl.path, False, "cancelled")
    if code in (0, 24):
        return Outcome(pl.path, True, "done")
    if code == 25:
        return Outcome(pl.path, False, "more files to remove than you allowed: stopped removing")
    last = [l for l in err if l.strip()][-3:]
    return Outcome(pl.path, False, ("some files could not be copied: " if code == 23 else f"rsync {code}: ")
                   + " / ".join(last))
