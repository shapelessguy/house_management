"""One-way backup of the phone's files to the PC, through adb over the USB cable.

The phone is only read: files are listed (find + stat) and copied (adb pull); nothing on
it is written, moved or deleted. On the PC, each chosen file goes to
<destination>/<its path under /sdcard>, written or overwritten; a file already there with
the same size and modification time is skipped (adb pull -a keeps the phone's times).
Files gone from the phone stay on the PC.

The settings (destination folder, what is ticked) are in CONFIG.
Needs USB debugging on, and this PC allowed by the phone (it asks once).
"""
from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable

from trigger import SERIAL

ROOT = "/sdcard"            # the phone's internal storage, as adb sees it
CONFIG = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "phone_backup" / "config.json"
DEFAULT_DEST = Path.home() / "PhoneBackup"
PULL_BATCH = 100            # files per adb pull (same folder)


class PhoneError(RuntimeError):
    pass


def adb_path() -> str:
    found = shutil.which("adb")
    sdk = Path.home() / "Android" / "Sdk" / "platform-tools" / "adb"
    if found:
        return found
    if sdk.is_file():
        return str(sdk)
    raise PhoneError("adb not found (Android SDK platform-tools)")


def _adb(*args: str, timeout: float = 120) -> subprocess.CompletedProcess:
    cmd = [adb_path(), *(("-s", SERIAL) if SERIAL else ()), *args]
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)


def device_state() -> str:
    """'device' when it can be used; else 'unauthorized', 'offline', 'missing'..."""
    try:
        r = _adb("get-state", timeout=10)
    except (subprocess.TimeoutExpired, PhoneError):
        return "missing"
    if r.returncode == 0:
        return r.stdout.strip()
    err = r.stderr.lower()
    return "unauthorized" if "unauthorized" in err else "offline" if "offline" in err else "missing"


def wait_for_device(timeout: float = 30.0, on_state: Callable[[str], None] = lambda s: None,
                    cancelled: Callable[[], bool] = lambda: False) -> str:
    """Wait until adb can use the phone (just plugged in: its adb connection comes up a moment
    after its files do; not allowed yet: the user may accept the prompt). Returns the last
    state; on_state(state) when it changes."""
    import time
    end, last = time.monotonic() + timeout, None
    while True:
        state = device_state()
        if state != last:
            on_state(state)
            last = state
        if state == "device" or time.monotonic() >= end or cancelled():
            return state
        time.sleep(0.5)


def explain(state: str) -> str:
    return {"unauthorized": "The phone has not allowed this PC yet: unlock it and accept the USB debugging prompt.",
            "offline": "The phone is offline for adb: unplug it and plug it in again.",
            "missing": "The phone is not reachable by adb: is it plugged in, with USB debugging on?"
            }.get(state, f"adb says the phone is {state}.")


@dataclass
class Entry:
    path: str                   # full path on the phone
    is_dir: bool
    size: int = 0
    mtime: int = 0

    @property
    def name(self) -> str:
        return self.path.rsplit("/", 1)[-1] or self.path


STAT = "xargs -0 stat -c '%f|%s|%Y|%n' 2>/dev/null"


def _stat(script: str) -> list[Entry]:
    """Run `script` on the phone (it prints stat lines: STAT); folders and files only."""
    state = device_state()
    if state != "device":
        raise PhoneError(explain(state))
    r = _adb("shell", script)
    if r.returncode not in (0, 1) and not r.stdout:
        raise PhoneError(f"reading the phone failed: {r.stderr.strip()}")
    out = []
    for line in r.stdout.splitlines():
        parts = line.split("|", 3)
        if len(parts) != 4:
            continue
        mode, size, mtime, path = parts
        try:
            kind = int(mode, 16) & 0o170000
        except ValueError:
            continue
        if kind not in (0o040000, 0o100000):      # no links, devices...
            continue
        is_dir = kind == 0o040000
        out.append(Entry(path.rstrip("/").replace("//", "/"), is_dir, 0 if is_dir else int(size), int(mtime)))
    return out


def list_dir(path: str = ROOT) -> list[Entry]:
    """What one folder of the phone holds (not deeper): folders first, then files, by name."""
    q = shlex.quote(path.rstrip("/") + "/")
    rows = _stat(f"find {q} -mindepth 1 -maxdepth 1 -print0 2>/dev/null | {STAT}")
    return sorted(rows, key=lambda e: (not e.is_dir, e.name.casefold()))


def resolve_files(paths: Iterable[str]) -> list[Entry]:
    """Every file the paths stand for as they are now (a folder: all it holds, however deep),
    each once. Paths gone from the phone are left out."""
    paths = sorted(set(paths))
    if not paths:
        return []
    starts = " ".join(shlex.quote(p) for p in paths)
    seen, out = set(), []
    for e in _stat(f"find {starts} -type f -print0 2>/dev/null | {STAT}"):
        if not e.is_dir and e.path not in seen:
            seen.add(e.path)
            out.append(e)
    return out


# ------------------------------------------------------------ settings

def load_config() -> dict:
    try:
        c = json.loads(CONFIG.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        c = {}
    return {**c, "destination": str(c.get("destination") or DEFAULT_DEST), "selected": list(c.get("selected") or [])}


def save_config(cfg: dict) -> None:
    CONFIG.parent.mkdir(parents=True, exist_ok=True)
    tmp = CONFIG.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(CONFIG)


# ------------------------------------------------------------ backup

def target(dest: Path, f: Entry, root: str = ROOT) -> Path:
    return dest / f.path[len(root):].lstrip("/")


def up_to_date(dest: Path, f: Entry) -> bool:
    try:
        st = target(dest, f).stat()
    except OSError:
        return False
    return st.st_size == f.size and int(st.st_mtime) == f.mtime


@dataclass
class Result:
    copied: int = 0
    skipped: int = 0
    failed: list[str] = field(default_factory=list)
    bytes: int = 0
    cancelled: bool = False


def _landed(dest: Path, batch: list[Entry]) -> tuple[int, str]:
    """How much of a batch is on the PC now (bytes, each file at most its size), and the file
    being written (the first one not complete yet)."""
    total, current = 0, ""
    for f in batch:
        try:
            n = min(target(dest, f).stat().st_size, f.size)
        except OSError:
            n = 0
        total += n
        if not current and n < f.size:
            current = f.name
    return total, current


def backup(files: list[Entry], dest: Path, progress: Callable[[int, int, str], None] = lambda *a: None,
           cancelled: Callable[[], bool] = lambda: False) -> Result:
    """Copy `files` from the phone into dest (write/overwrite; unchanged ones skipped).
    progress(done_bytes, total_bytes, what) about twice a second while it copies. Cancelling
    stops the copy at once; a file left half-written is removed."""
    res = Result()
    todo = []
    for f in files:
        if up_to_date(dest, f):
            res.skipped += 1
        else:
            todo.append(f)
    total = sum(f.size for f in todo)
    progress(0, total, f"{res.skipped:,} already up to date, {len(todo):,} to copy")
    by_dir: dict[Path, list[Entry]] = {}
    for f in todo:
        by_dir.setdefault(target(dest, f).parent, []).append(f)
    done_bytes, done_files = 0, 0
    for folder, group in by_dir.items():
        for i in range(0, len(group), PULL_BATCH):
            batch = group[i:i + PULL_BATCH]
            if cancelled():
                res.cancelled = True
                return res
            folder.mkdir(parents=True, exist_ok=True)
            for f in batch:                     # an old copy would count as already written
                target(dest, f).unlink(missing_ok=True)
            cmd = [adb_path(), *(("-s", SERIAL) if SERIAL else ()), "pull", "-a", *(f.path for f in batch), str(folder)]
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                    encoding="utf-8", errors="replace")
            while True:
                try:
                    proc.wait(0.5)
                    break
                except subprocess.TimeoutExpired:
                    pass
                if cancelled():
                    proc.kill()
                    proc.wait()
                    for f in batch:             # half-written: not kept
                        if not up_to_date(dest, f):
                            target(dest, f).unlink(missing_ok=True)
                        else:
                            res.copied += 1
                            res.bytes += f.size
                    res.cancelled = True
                    return res
                landed, current = _landed(dest, batch)
                progress(done_bytes + landed, total,
                         f"{done_files + sum(1 for f in batch if up_to_date(dest, f)):,} / {len(todo):,} files · {current}")
            out = proc.stdout.read().strip().splitlines()
            why = out[-1] if proc.returncode != 0 and out else ""
            for f in batch:
                if up_to_date(dest, f):
                    res.copied += 1
                    res.bytes += f.size
                else:
                    res.failed.append(f"{f.path}: {why or 'not copied'}")
            done_bytes += sum(f.size for f in batch)
            done_files += len(batch)
            progress(done_bytes, total, f"{done_files:,} / {len(todo):,} files")
    return res
