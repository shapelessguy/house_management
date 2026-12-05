"""Starting programs on Linux: a desktop entry as the menu starts it, or a command line.

Started detached (a session of their own, output discarded), so they outlive CyanManager.
As administrator only in the admin helper (admin.py), which runs as root: this launcher
does not elevate anything itself.
"""
from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
from pathlib import Path

from cyanmanager.core.models import LaunchSpec
from .catalog import data_dirs, read_entry


def entry_path(entry_id: str) -> Path | None:
    """The .desktop file of an entry id (kde-org.kde.foo -> applications/kde/org.kde.foo.desktop too)."""
    for base in data_dirs():
        apps = base / "applications"
        direct = apps / f"{entry_id}.desktop"
        if direct.is_file():
            return direct
        if "-" in entry_id and apps.is_dir():
            for path in apps.rglob("*.desktop"):
                if str(path.relative_to(apps))[: -len(".desktop")].replace(os.sep, "-") == entry_id:
                    return path
    return None


def _spawn(cmd: list[str], cwd: str | None = None) -> None:
    subprocess.Popen(cmd, cwd=cwd or None, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True, close_fds=True)


class DesktopLauncher:
    def launch(self, spec: LaunchSpec) -> None:
        if spec.elevated and os.geteuid() != 0:
            raise RuntimeError("as administrator: only through the admin helper")
        if spec.entry:
            path = entry_path(spec.entry)
            if path is None:
                raise RuntimeError(f"no desktop entry {spec.entry!r}")
            if not spec.args and not spec.elevated:
                _spawn(["gio", "launch", str(path)])
                return
            # with arguments, or as root (gio needs the user's session): its Exec, field codes
            # (%F...) dropped, then the arguments
            entry = read_entry(path) or {}
            try:
                words = shlex.split(entry.get("Exec", ""))
            except ValueError:
                words = entry.get("Exec", "").split()
            words = [w for w in words if not re.fullmatch(r"%[a-zA-Z]", w)]
            if not words:
                raise RuntimeError(f"{spec.entry}: its desktop entry has no Exec")
            cmd = [*words, *spec.args]
            _spawn(cmd, spec.cwd or entry.get("Path") or None)
            return
        if not spec.command:
            raise RuntimeError("nothing to start")
        cmd = list(spec.command)
        if shutil.which(cmd[0]) is None and not os.path.isfile(cmd[0]):
            raise RuntimeError(f"{cmd[0]} not found")
        _spawn(cmd, spec.cwd)
