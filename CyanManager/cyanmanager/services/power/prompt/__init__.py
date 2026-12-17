"""A "still there?" window on every screen, always on top (__main__.py), as a program of its
own like the volume symbol, so its windows stay out of CyanManager's process. PromptProcess
shows it; close() takes it away."""
from __future__ import annotations

import os
import subprocess
import sys


class PromptProcess:
    def __init__(self, title: str, text: str, seconds: int):
        """text: "{left}" is filled with the time left (M:SS)."""
        env = dict(os.environ)
        if env.get("WAYLAND_DISPLAY"):          # through Xwayland: a window there may stay on top
            env["QT_QPA_PLATFORM"] = "xcb"
        self._proc = subprocess.Popen([sys.executable, "-m", "cyanmanager.services.power.prompt", title, text,
                                       str(int(seconds))], stdin=subprocess.PIPE, env=env,
                                      creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

    def close(self) -> None:
        p = self._proc
        try:
            p.stdin.close()                     # it quits when its input ends
            p.wait(3)
        except Exception:
            p.kill()
