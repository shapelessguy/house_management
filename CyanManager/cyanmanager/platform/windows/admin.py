"""The admin helper on Windows (common/admin.py): started with UAC's prompt, every time
CyanManager starts, it moves and closes every window and sends the input. Windows' UIPI
refuses those from a program that is not elevated into one that is; through the helper
they reach every program the same way. It also starts the programs marked "as
administrator" that are registered (no prompt each time).

The registry: HKLM\\SOFTWARE\\CyanManager, value AdminCommands (JSON), that only an
administrator can write: written through UAC's prompt.
"""
from __future__ import annotations

import base64
import json
import subprocess
import sys
from pathlib import Path

DESKTOP = ("set_window", "close_window")
INPUT = ("move", "click", "scroll", "press", "type_text", "screenshot")
MODULE = "cyanmanager.platform.windows.admin"
TASK = "CyanManager admin helper"   # an older CyanManager's way to skip the prompt: removed when the helper starts
REG_KEY, REG_VALUE = r"SOFTWARE\CyanManager", "AdminCommands"
_NO_WINDOW = 0x08000000     # CREATE_NO_WINDOW


def _pythonw() -> str:
    exe = Path(sys.executable)
    windowless = exe.with_name("pythonw.exe")
    return str(windowless if windowless.is_file() else exe)


def _schtasks(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["schtasks", *args], capture_output=True, text=True, creationflags=_NO_WINDOW)


def task_exists() -> bool:
    return _schtasks("/query", "/tn", TASK).returncode == 0


def spawn(args: list[str]):
    """Python, elevated, without a console: UAC asks."""
    from . import win32
    r = win32.ShellExecuteW(None, "runas", _pythonw(), subprocess.list2cmdline(args), None, win32.SW_HIDE)
    if (r or 0) <= 32:          # ShellExecute's errors are the values up to 32 (5: refused)
        raise RuntimeError(f"Windows did not start it as administrator (error {r}: the prompt refused?)")
    return lambda: None


class HklmRegistry:
    """The commands allowed to run as administrator (common/admin.AdminRegistry)."""

    def read(self) -> list[dict]:
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, REG_KEY, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as k:
                text, _ = winreg.QueryValueEx(k, REG_VALUE)
        except FileNotFoundError:
            return []
        return list(json.loads(text).get("commands", []))

    def write(self, commands: list[dict]) -> None:
        text = json.dumps({"commands": commands}, ensure_ascii=False)
        b64 = base64.b64encode(text.encode("utf-8")).decode("ascii")
        inner = ("$j = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('%s')); "
                 "$k = [Microsoft.Win32.RegistryKey]::OpenBaseKey('LocalMachine', 'Registry64').CreateSubKey('%s'); "
                 "$k.SetValue('%s', $j); $k.Close()" % (b64, REG_KEY, REG_VALUE))
        encoded = base64.b64encode(inner.encode("utf-16-le")).decode("ascii")
        outer = ("Start-Process -FilePath powershell.exe -Verb RunAs -Wait -WindowStyle Hidden "
                 f"-ArgumentList '-NoProfile','-EncodedCommand','{encoded}'")
        subprocess.run(["powershell", "-NoProfile", "-Command", outer], capture_output=True, text=True,
                       creationflags=_NO_WINDOW)
        if self.read() != json.loads(text)["commands"]:
            raise RuntimeError("not registered to run as administrator (UAC refused?)")


def helper_main(address: str, key: str) -> None:
    from ..common.admin import guarded, serve
    from .catalog import StartMenuCatalog
    from .desktop import WinDesktop
    from .input import WindowsInput
    from .launcher import WindowsLauncher
    from .sensors import PresentMon
    if task_exists():
        _schtasks("/delete", "/tn", TASK, "/f")
    desktop, keys = WinDesktop(), WindowsInput()
    handlers = {**{n: getattr(desktop, n) for n in DESKTOP}, **{n: getattr(keys, n) for n in INPUT},
                "sensors": PresentMon().sensors}     # the FPS: PresentMon's ETW session needs administrator
    serve(address, key, handlers, guarded(WindowsLauncher(StartMenuCatalog()), HklmRegistry()))   # "runas": no prompt when elevated
