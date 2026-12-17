"""Programs a service keeps running, on any OS: found on the PATH, in the places given (where
this OS installs them), or under the tools folders (<config dir>/tools/, where the services'
installers put what they download; the platform's own, shipped with the code); started in
the background."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Sequence

import psutil

EXE = ".exe" if sys.platform == "win32" else ""


def own_systemd_unit(cgroup: str | None = None) -> str | None:
    """The systemd user service this process runs in (cyanmanager-tray.service,
    app-cyanmanager@autostart.service...), None if none (Windows, a terminal's scope)."""
    if cgroup is None:
        try:
            cgroup = Path("/proc/self/cgroup").read_text()
        except OSError:
            return None
    last = cgroup.strip().splitlines()[-1].rsplit("/", 1)[-1] if cgroup.strip() else ""
    return last if last.endswith(".service") else None


class Programs:
    def __init__(self, tools: Path | Sequence[Path], known: dict[str, list[str]] | None = None):
        self.folders = [Path(tools)] if isinstance(tools, (str, Path)) else [Path(t) for t in tools]
        self.tools = self.folders[0]       # where installers put theirs
        self.known = known or {}           # name -> paths this OS installs it at

    def find(self, name: str) -> str | None:
        hit = shutil.which(name)
        if hit:
            return hit
        for p in self.known.get(name.casefold(), []):
            if Path(p).is_file():
                return str(p)
        want = {name.casefold(), (name + EXE).casefold()}
        for folder in self.folders:
            for root, _dirs, files in os.walk(folder):
                for f in files:
                    if f.casefold() in want:
                        path = Path(root) / f
                        if EXE or os.access(path, os.X_OK):
                            return str(path)
        return None

    def spawn(self, argv: Sequence[str], log: Path | None = None) -> subprocess.Popen:
        out = open(log, "w", encoding="utf-8") if log else subprocess.DEVNULL
        try:
            kw: dict = {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" \
                else {"start_new_session": True}
            return subprocess.Popen(list(argv), stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                    cwd=str(Path(argv[0]).parent) if Path(argv[0]).is_absolute() else None, **kw)
        finally:
            if log:
                out.close()

    def spawn_outliving(self, argv: Sequence[str], unit: str) -> subprocess.Popen:
        """spawn, but where there is systemd, in a user unit of its own, `unit`, that systemd
        stops only after CyanManager's: in CyanManager's own unit, the session's end sends
        both SIGTERM at once, and the program is gone before CyanManager's last use of it
        (OpenRGB, for the lights off). Elsewhere: spawn."""
        ours, run = own_systemd_unit(), shutil.which("systemd-run")
        if not (ours and run):
            return self.spawn(argv)
        return subprocess.Popen([run, "--user", "--collect", "--quiet", f"--unit={unit}", "-p", f"Before={ours}",
                                 *argv], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, start_new_session=True)

    def running(self, path: str) -> list[int]:
        out = []
        for p in psutil.process_iter(["exe"]):
            try:
                if p.info["exe"] and os.path.samefile(p.info["exe"], path):
                    out.append(p.pid)
            except (psutil.Error, OSError):
                pass
        return out

    def kill(self, pids: Sequence[int]) -> None:
        for pid in pids:
            try:
                psutil.Process(pid).kill()
            except psutil.Error:
                pass
