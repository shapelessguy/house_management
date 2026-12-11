"""Starting programs on Linux: a desktop entry as the menu starts it, or a command line.

Started detached (a session and a systemd scope of their own, output discarded), so they
outlive CyanManager, and a restart of its unit does not take them along.
As administrator only through the admin launcher (admin.py, admin_run.py): this launcher
does not elevate anything itself, it only says what would run (resolve, admin_run's).
"""
from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
from pathlib import Path

from cyanmanager.core.models import LaunchSpec
from . import admin_run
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


def _scoped(cmd: list[str]) -> list[str]:
    """cmd run in a systemd scope of its own (app.slice), as the menu's launcher does: not in
    CyanManager's cgroup, so stopping or restarting CyanManager's unit leaves it running."""
    if not shutil.which("systemd-run"):
        return cmd
    name = re.sub(r"[^A-Za-z0-9_.-]+", "_", Path(cmd[0]).name)[:40] or "app"
    return ["systemd-run", "--user", "--scope", "--collect", "--quiet", "--slice=app.slice",
            f"--unit=app-cyanmanager-{name}-{os.urandom(4).hex()}", "--", *cmd]


def _spawn(cmd: list[str], cwd: str | None = None) -> subprocess.Popen:
    return subprocess.Popen(_scoped(cmd), cwd=cwd or None, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True, close_fds=True)


def _exec_words(path: Path) -> tuple[list[str], dict]:
    """A desktop entry's Exec, field codes (%F...) dropped, and the entry."""
    entry = read_entry(path) or {}
    try:
        words = shlex.split(entry.get("Exec", ""))
    except ValueError:
        words = entry.get("Exec", "").split()
    return [w for w in words if not re.fullmatch(r"%[a-zA-Z]", w)], entry


class DesktopLauncher:
    def resolve(self, spec: LaunchSpec) -> dict:
        """What running it as root runs: {"argv", "cwd", "files"} (admin_run.resolve)."""
        try:
            return admin_run.resolve(spec.to_dict())
        except admin_run.Refused as e:
            raise RuntimeError(str(e)) from None

    def launch(self, spec: LaunchSpec) -> subprocess.Popen | None:
        if spec.elevated:
            raise RuntimeError("as administrator: only through the admin launcher")
        if spec.entry:
            path = entry_path(spec.entry)
            if path is None:
                raise RuntimeError(f"no desktop entry {spec.entry!r}")
            if not spec.args:
                _spawn(["gio", "launch", str(path)])
                return None     # gio ends at once: what it starts cannot be waited for
            # with arguments: its Exec, field codes (%F...) dropped, then the arguments
            words, entry = _exec_words(path)
            if not words:
                raise RuntimeError(f"{spec.entry}: its desktop entry has no Exec")
            cmd = [*words, *spec.args]
            return _spawn(cmd, spec.cwd or entry.get("Path") or None)
        if not spec.command:
            raise RuntimeError("nothing to start")
        cmd = list(spec.command)
        if shutil.which(cmd[0]) is None and not os.path.isfile(cmd[0]):
            raise RuntimeError(f"{cmd[0]} not found")
        return _spawn(cmd, spec.cwd)
