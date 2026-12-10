"""Folder Icon on Windows: Explorer's right-click entry for folders is a verb under the user's
classes (HKCU\\Software\\Classes\\Directory\\shell\\CyanManagerFolderIcon, and Directory\\Background
for inside an open folder; no admin needed; on Windows 11 under "Show more options"), and this
module is the program it runs: pythonw -m cyanmanager.platform.windows.folder_icon_window FOLDER.

What the window needs from Windows: file attributes (SetFileAttributesW: desktop.ini hidden and
system, the folder read-only, else Explorer ignores desktop.ini) and SHChangeNotify, so Explorer
draws the new icon without a restart. Explorer shows folder icons on network shares too: nothing
to allow there. winreg and ctypes are imported where used: command() is pure."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from ..common.folder_icon import APP_ICON_ICO

KEY = r"Software\Classes\Directory\shell\CyanManagerFolderIcon"                # on a folder
BACKGROUND_KEY = r"Software\Classes\Directory\Background\shell\CyanManagerFolderIcon"   # inside one
KEYS = {KEY: "%1", BACKGROUND_KEY: "%V"}             # the folder Explorer passes: the one clicked, the open one
MODULE = "cyanmanager.platform.windows.folder_icon_window"
ICON = str(APP_ICON_ICO)                              # Folder Icon's own

SHCNE_UPDATEDIR, SHCNE_UPDATEITEM, SHCNE_ASSOCCHANGED = 0x1000, 0x2000, 0x08000000
SHCNF_IDLIST, SHCNF_PATHW = 0x0, 0x5
INVALID_FILE_ATTRIBUTES = 0xFFFFFFFF


def command(python: str, folder: str = "%1") -> str:
    """The verb's command: windowless Python running this module on the folder."""
    exe = Path(python)
    windowless = exe.with_name("pythonw.exe")
    exe = windowless if windowless.is_file() else exe
    return subprocess.list2cmdline([str(exe), "-m", MODULE]) + f' "{folder}"'


def folder_arg(arg: str) -> str:
    """The folder as Explorer meant it: inside a drive's root %V is F:\\, and "F:\\" reaches
    Python as F:" (the backslash escapes the quote)."""
    return arg[:-1] + "\\" if arg.endswith('"') else arg


class WindowsFolderIconMenu:
    def __init__(self, python: str | None = None):
        self.python = python or sys.executable

    def installed(self) -> bool:
        import winreg
        try:
            for key in KEYS:
                winreg.OpenKey(winreg.HKEY_CURRENT_USER, key).Close()
            return True
        except FileNotFoundError:
            return False

    def install(self) -> None:
        import winreg
        for key, folder in KEYS.items():
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key) as k:
                winreg.SetValueEx(k, "MUIVerb", 0, winreg.REG_SZ, "Folder icon…")
                winreg.SetValueEx(k, "Icon", 0, winreg.REG_SZ, ICON)
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key + r"\command") as k:
                winreg.SetValueEx(k, "", 0, winreg.REG_SZ, command(self.python, folder))

    def remove(self) -> None:
        import winreg
        for key in KEYS:
            for k in (key + r"\command", key):        # DeleteKey takes no key with subkeys
                try:
                    winreg.DeleteKey(winreg.HKEY_CURRENT_USER, k)
                except FileNotFoundError:
                    pass


class WindowsFolderOps:
    def set_attributes(self, path: Path, add: int = 0, remove: int = 0) -> None:
        import ctypes
        k32 = ctypes.windll.kernel32
        k32.GetFileAttributesW.restype = ctypes.c_uint32
        attrs = k32.GetFileAttributesW(str(path))
        if attrs == INVALID_FILE_ATTRIBUTES:
            return
        new = (attrs | add) & ~remove
        if new != attrs:
            k32.SetFileAttributesW(str(path), new)

    def is_network(self, path: Path) -> bool:
        return False                 # Explorer reads desktop.ini on shares as well

    def allow_network_icons(self) -> bool:
        return False

    def changed(self, folder: Path) -> None:
        import ctypes
        shell32 = ctypes.windll.shell32
        shell32.SHChangeNotify(SHCNE_UPDATEITEM, SHCNF_PATHW, ctypes.c_wchar_p(str(folder)), None)
        shell32.SHChangeNotify(SHCNE_UPDATEDIR, SHCNF_PATHW, ctypes.c_wchar_p(str(folder.parent)), None)
        # the same .ico name with a new picture: Explorer's icon cache keeps the old one otherwise
        shell32.SHChangeNotify(SHCNE_ASSOCCHANGED, SHCNF_IDLIST, None, None)

