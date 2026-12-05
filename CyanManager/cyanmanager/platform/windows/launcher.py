"""Starting programs on Windows, as the old CyanManager did: a Start menu app through
shell:AppsFolder, a program or script with its arguments, as administrator through
ShellExecute's "runas": in the admin helper (admin.py), already elevated, so Windows does
not ask each time.

Started detached (no console, their own process group), so they outlive CyanManager.
"""
from __future__ import annotations

import ntpath
import os
import shutil
import subprocess

from cyanmanager.core.models import LaunchSpec
from . import win32
from .catalog import StartMenuCatalog

_DETACHED = 0x00000008 | 0x00000200     # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP


def _shell(verb: str, file: str, params: str = "", cwd: str | None = None) -> None:
    r = win32.ShellExecuteW(None, verb, file, params or None, cwd or None, win32.SW_SHOWNORMAL)
    if (r or 0) <= 32:          # ShellExecute's errors are the values up to 32
        raise RuntimeError(f"Windows could not start {file} (error {r})")


class WindowsLauncher:
    def __init__(self, catalog: StartMenuCatalog):
        self.catalog = catalog

    def launch(self, spec: LaunchSpec) -> None:
        if spec.entry:
            app = self.catalog.find(spec.entry)
            if app is None:
                raise RuntimeError(f"no Start menu app {spec.entry!r} (not installed?)")
            params = subprocess.list2cmdline(spec.args)
            if app.command and (spec.args or spec.elevated):      # a program file: it takes arguments
                _shell("runas" if spec.elevated else "open", app.command, params, spec.cwd or ntpath.dirname(app.command))
            else:
                _shell("runas" if spec.elevated else "open", "shell:AppsFolder\\" + app.id, params, spec.cwd)
            return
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
        if spec.elevated:
            _shell("runas", exe, subprocess.list2cmdline(cmd[1:]), cwd)
            return
        subprocess.Popen([exe, *cmd[1:]], cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, creationflags=_DETACHED, close_fds=True)
