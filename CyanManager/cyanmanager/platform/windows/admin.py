"""The admin helper on Windows (common/admin.py): started with UAC's prompt, it moves and
closes every window and sends the input. Windows' UIPI refuses those from a program that
is not elevated into one that is; through the helper they reach every program the same way.
It also starts the programs marked "as administrator" (no prompt each time).

Without a password (set_prompt(False)): a scheduled task, created once (UAC asks then), runs
the helper with the highest privileges, which Windows does without asking. CyanManager
leaves it the pipe's address and key in a file and runs the task. The helper's code is in
the user's folder: any program running as the user can then become administrator without
UAC asking - the user's choice.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from xml.sax.saxutils import escape

DESKTOP = ("set_window", "close_window")
INPUT = ("move", "click", "scroll", "press", "type_text", "screenshot")
MODULE = "cyanmanager.platform.windows.admin"
TASK = "CyanManager admin helper"
_NO_WINDOW = 0x08000000     # CREATE_NO_WINDOW


def _handoff() -> Path:
    from cyanmanager.paths import config_dir
    return config_dir() / "admin-pipe.json"


def _pythonw() -> str:
    exe = Path(sys.executable)
    windowless = exe.with_name("pythonw.exe")
    return str(windowless if windowless.is_file() else exe)


def _schtasks(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["schtasks", *args], capture_output=True, text=True, creationflags=_NO_WINDOW)


def task_exists() -> bool:
    return _schtasks("/query", "/tn", TASK).returncode == 0


def spawn(args: list[str]):
    """Python, elevated, without a console: through the task if there is one (no prompt),
    else UAC asks."""
    if task_exists():
        address, key = args[-2], args[-1]
        _handoff().write_text(json.dumps({"address": address, "key": key}), encoding="utf-8")
        r = _schtasks("/run", "/tn", TASK)
        if r.returncode:
            raise RuntimeError(f"the task {TASK!r} did not run: {r.stderr.strip() or r.returncode}")
        return lambda: None
    from . import win32
    r = win32.ShellExecuteW(None, "runas", _pythonw(), subprocess.list2cmdline(args), None, win32.SW_HIDE)
    if (r or 0) <= 32:          # ShellExecute's errors are the values up to 32 (5: refused)
        raise RuntimeError(f"Windows did not start it as administrator (error {r}: the prompt refused?)")
    return lambda: None


def helper_main(address: str, key: str) -> None:
    from ..common.admin import serve
    from .catalog import StartMenuCatalog
    from .desktop import WinDesktop
    from .input import WindowsInput
    from .launcher import WindowsLauncher
    from .sensors import PresentMon
    desktop, keys = WinDesktop(), WindowsInput()
    handlers = {**{n: getattr(desktop, n) for n in DESKTOP}, **{n: getattr(keys, n) for n in INPUT},
                "sensors": PresentMon().sensors}     # the FPS: PresentMon's ETW session needs administrator
    serve(address, key, handlers, WindowsLauncher(StartMenuCatalog()).launch)   # "runas": no prompt when elevated


def task_main() -> None:
    """Run by the task: the pipe's address and key from the file CyanManager left."""
    path = _handoff()
    data = json.loads(path.read_text(encoding="utf-8"))
    path.unlink()
    helper_main(data["address"], data["key"])


def _task_xml() -> str:
    from ..common.admin import ROOT
    user = f"{os.environ.get('USERDOMAIN', '')}\\{os.environ.get('USERNAME', '')}".lstrip("\\")
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>CyanManager's admin helper, without UAC's prompt (python -m cyanmanager admin-prompt on: removes it)</Description></RegistrationInfo>
  <Principals><Principal id="Author"><UserId>{escape(user)}</UserId><LogonType>InteractiveToken</LogonType><RunLevel>HighestAvailable</RunLevel></Principal></Principals>
  <Settings><MultipleInstancesPolicy>Parallel</MultipleInstancesPolicy><DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries><StopIfGoingOnBatteries>false</StopIfGoingOnBatteries><ExecutionTimeLimit>PT0S</ExecutionTimeLimit><Enabled>true</Enabled></Settings>
  <Actions Context="Author"><Exec><Command>{escape(_pythonw())}</Command><Arguments>-m {MODULE}</Arguments><WorkingDirectory>{escape(ROOT)}</WorkingDirectory></Exec></Actions>
</Task>
"""


def _elevated_schtasks(args: str) -> None:
    """schtasks as administrator (UAC asks), waited for."""
    ps = f"Start-Process -FilePath schtasks.exe -ArgumentList '{args.replace(chr(39), chr(39) * 2)}' -Verb RunAs -Wait -WindowStyle Hidden"
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True, creationflags=_NO_WINDOW)


def set_prompt(on: bool) -> str:
    """Whether starting the helper asks UAC: the task removed or created."""
    if on:
        _elevated_schtasks(subprocess.list2cmdline(["/delete", "/tn", TASK, "/f"]))
        if task_exists():
            raise RuntimeError(f"the task {TASK!r} was not removed (UAC refused?)")
        return f"the admin helper asks UAC again (task {TASK!r} removed)"
    fd, path = tempfile.mkstemp(suffix=".xml")
    os.close(fd)
    try:
        Path(path).write_text(_task_xml(), encoding="utf-16")
        _elevated_schtasks(subprocess.list2cmdline(["/create", "/tn", TASK, "/xml", path, "/f"]))
    finally:
        os.unlink(path)
    if not task_exists():
        raise RuntimeError(f"the task {TASK!r} was not created (UAC refused?)")
    return f"the admin helper starts without UAC (task {TASK!r})"


if __name__ == "__main__":         # the task: python -m cyanmanager.platform.windows.admin
    task_main()
