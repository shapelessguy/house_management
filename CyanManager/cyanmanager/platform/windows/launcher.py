"""Starting programs on Windows, as the old CyanManager did: a Start menu app through
shell:AppsFolder, a program or script with its arguments, as administrator through
ShellExecute's "runas": in the admin helper (admin.py), already elevated, so Windows does
not ask each time.

Started detached (no console, their own process group), so they outlive CyanManager.
What runs as administrator is resolve()d the same in CyanManager and in the helper, so
that it can be registered (common/admin.py): the program file (the files the user could
change, by their content) and its arguments.
"""
from __future__ import annotations

import ntpath
import os
import shutil
import subprocess

from cyanmanager.core.models import LaunchSpec
from ..common.admin import fingerprints
from . import win32
from .catalog import StartMenuCatalog

_DETACHED = 0x00000008 | 0x00000200     # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP


def _shell(verb: str, file: str, params: str = "", cwd: str | None = None) -> None:
    r = win32.ShellExecuteW(None, verb, file, params or None, cwd or None, win32.SW_SHOWNORMAL)
    if (r or 0) <= 32:          # ShellExecute's errors are the values up to 32
        raise RuntimeError(f"Windows could not start {file} (error {r})")


def _protected(path: str) -> bool:
    """In Windows' own folders or Program Files: only an administrator can change it."""
    roots = [os.environ.get(v) for v in ("SystemRoot", "ProgramFiles", "ProgramFiles(x86)", "ProgramW6432")]
    p = ntpath.normcase(ntpath.abspath(path))
    return any(r and p.startswith(ntpath.normcase(ntpath.abspath(r)) + "\\") for r in roots)


class WindowsLauncher:
    def __init__(self, catalog: StartMenuCatalog):
        self.catalog = catalog

    def resolve(self, spec: LaunchSpec) -> dict:
        """What running it as administrator runs: {"file", "params", "cwd", "files"} (common/admin.py)."""
        if spec.entry:
            app = self.catalog.find(spec.entry)
            if app is None:
                raise RuntimeError(f"no Start menu app {spec.entry!r} (not installed?)")
            if app.command:
                file, cwd = app.command, spec.cwd or ntpath.dirname(app.command)
            else:
                file, cwd = "shell:AppsFolder\\" + app.id, spec.cwd
            params = list(spec.args)
        elif spec.command:
            cmd = list(spec.command)
            file = cmd[0] if os.path.isfile(cmd[0]) else shutil.which(cmd[0])
            if file is None:
                drive = ntpath.splitdrive(cmd[0])[0]
                if drive and not os.path.exists(drive + "\\"):
                    raise RuntimeError(f"drive {drive} is not available (locked or disconnected?)")
                raise RuntimeError(f"{cmd[0]} not found")
            file = ntpath.abspath(file)
            cwd, params = spec.cwd or (ntpath.dirname(file) if ntpath.isabs(cmd[0]) else ""), cmd[1:]
        else:
            raise RuntimeError("nothing to start")
        return {"file": file, "params": params, "cwd": cwd or "", "files": fingerprints([file, *params], _protected)}

    def start(self, run: dict) -> None:
        _shell("runas", run["file"], subprocess.list2cmdline(run["params"]), run["cwd"] or None)

    def launch(self, spec: LaunchSpec) -> subprocess.Popen | None:
        if spec.elevated:
            self.start(self.resolve(spec))
            return None
        if spec.entry:
            app = self.catalog.find(spec.entry)
            if app is None:
                raise RuntimeError(f"no Start menu app {spec.entry!r} (not installed?)")
            params = subprocess.list2cmdline(spec.args)
            if app.command and spec.args:      # a program file: it takes arguments
                _shell("open", app.command, params, spec.cwd or ntpath.dirname(app.command))
            else:
                _shell("open", "shell:AppsFolder\\" + app.id, params, spec.cwd)
            return None
        if not spec.command:
            raise RuntimeError("nothing to start")
        cmd = list(spec.command)
        exe = cmd[0] if os.path.isfile(cmd[0]) else shutil.which(cmd[0])
        if exe is None:
            drive = ntpath.splitdrive(cmd[0])[0]
            if drive and not os.path.exists(drive + "\\"):
                raise RuntimeError(f"drive {drive} is not available (locked or disconnected?)")
            raise RuntimeError(f"{cmd[0]} not found")
        cwd = spec.cwd or (ntpath.dirname(exe) if ntpath.isabs(cmd[0]) else None)
        return subprocess.Popen([exe, *cmd[1:]], cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, creationflags=_DETACHED, close_fds=True)
