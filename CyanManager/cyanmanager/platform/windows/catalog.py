"""Installed applications on Windows: the Start menu's apps, as the AppsFolder (Get-StartApps) lists them
(the old CyanManager's get_uwp_apps).

An app's id is its AppID, what `shell:AppsFolder\\<AppID>` starts: a store app's
AppUserModelID (Microsoft.WindowsCalculator_8wekyb3d8bbwe!App), a program's own
AppUserModelID (Chrome), or a program file under a known folder
({6D809377-...}\\Notepad++\\notepad++.exe). Its command is that program file, when the
AppID names one, else the program its Start menu shortcut points at (an app that names
itself, like VS Code or Telegram, has a window that may not say so: an elevated one hides
it): what runs, to tell it is running.
"""
from __future__ import annotations

import ctypes
import json
import logging
import ntpath
import os
import re
import subprocess
import threading
import time
import uuid
from ctypes import wintypes

from cyanmanager.core.models import InstalledApp

log = logging.getLogger(__name__)
_GUID = re.compile(r"\{[0-9A-Fa-f\-]{36}\}")
# Get-StartApps lists the same folder, without the shortcuts' targets
_PS = ("[Console]::OutputEncoding = [Text.Encoding]::UTF8; "
       "(New-Object -ComObject Shell.Application).NameSpace('shell:AppsFolder').Items() | "
       "ForEach-Object { [pscustomobject]@{Name=$_.Name; AppID=$_.Path; "
       "Target=$_.ExtendedProperty('System.Link.TargetParsingPath')} } | ConvertTo-Json")
# what only starts a web app and leaves: not the program that runs it
_LAUNCHERS = {"chrome_proxy.exe", "msedge_proxy.exe"}


def known_folder(guid: str) -> str:
    """A known folder's path ({6D809377-...}: Program Files), or the GUID if Windows has none."""
    fn = ctypes.windll.shell32.SHGetKnownFolderPath
    fn.argtypes = [ctypes.POINTER(ctypes.c_ubyte * 16), wintypes.DWORD, wintypes.HANDLE,
                   ctypes.POINTER(ctypes.c_wchar_p)]
    fn.restype = ctypes.c_long
    raw = (ctypes.c_ubyte * 16)(*uuid.UUID(guid).bytes_le)
    out = ctypes.c_wchar_p()
    if fn(ctypes.byref(raw), 0, None, ctypes.byref(out)) != 0 or not out.value:
        return guid
    path = out.value
    ctypes.windll.ole32.CoTaskMemFree(out)
    return path


def program_file(app_id: str) -> str:
    """The program an AppID names, if it names one (known folders resolved), else ""."""
    resolved = _GUID.sub(lambda m: known_folder(m.group(0)), app_id)
    if resolved.lower().endswith(".exe") and ntpath.isabs(resolved):
        return ntpath.normpath(resolved)
    return ""


def shortcut_program(target: str) -> str:
    """The program a Start menu shortcut points at, if it is one that keeps running, else ""."""
    t = (target or "").strip()
    if not (t.lower().endswith(".exe") and ntpath.isabs(t)) or ntpath.basename(t).lower() in _LAUNCHERS:
        return ""
    return ntpath.normpath(t)


def start_apps() -> list[dict]:
    # PowerShell writes in the console's code page unless told otherwise: a name like
    # "Grüße" would not decode (as the old CyanManager found)
    out = subprocess.run(["powershell", "-NoProfile", "-Command", _PS], capture_output=True, encoding="utf-8",
                         errors="replace", timeout=30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if out.returncode != 0:
        raise RuntimeError(f"Start menu apps not read: {out.stderr.strip()}")
    data = json.loads(out.stdout or "[]")
    return data if isinstance(data, list) else [data]


class StartMenuCatalog:
    TTL = 60.0

    def __init__(self):
        self._lock = threading.Lock()
        self._apps: list[InstalledApp] = []
        self._at = 0.0

    def list_installed(self) -> list[InstalledApp]:
        with self._lock:
            if not self._apps or time.monotonic() - self._at > self.TTL:
                try:
                    apps = []
                    for x in start_apps():
                        app_id, name = str(x.get("AppID") or ""), str(x.get("Name") or "")
                        if app_id and name:
                            command = program_file(app_id) or shortcut_program(str(x.get("Target") or ""))
                            if command and not os.path.exists(command):
                                continue        # a shortcut left behind: its program is gone
                            apps.append(InstalledApp(id=app_id, name=name, command=command))
                    self._apps, self._at = apps, time.monotonic()
                except Exception as e:
                    log.warning("Start menu apps not listed: %s", e)
            return list(self._apps)

    def find(self, entry: str) -> InstalledApp | None:
        """An entry by AppID, else by its Start menu name (what the old profiles stored)."""
        key = entry.casefold()
        apps = self.list_installed()
        return next((a for a in apps if a.id.casefold() == key), None) or \
            next((a for a in apps if a.name.casefold() == key), None)
