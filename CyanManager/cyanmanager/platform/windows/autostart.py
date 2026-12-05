"""Started at login on Windows: a value in the user's Run key
(HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run), which Windows runs at sign-in.
Through pythonw (no console), from the project's folder by the -m of an editable install."""
from __future__ import annotations

import subprocess
import sys
import winreg
from pathlib import Path

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE = "CyanManager"


class RunKeyAutostart:
    def enabled(self) -> bool:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
                winreg.QueryValueEx(k, VALUE)
            return True
        except FileNotFoundError:
            return False

    def command(self) -> str:
        exe = Path(sys.executable)
        windowless = exe.with_name("pythonw.exe")
        return subprocess.list2cmdline([str(windowless if windowless.is_file() else exe), "-m", "cyanmanager", "tray"])

    def set(self, on: bool) -> None:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            if on:
                winreg.SetValueEx(k, VALUE, 0, winreg.REG_SZ, self.command())
            elif self.enabled():
                winreg.DeleteValue(k, VALUE)
