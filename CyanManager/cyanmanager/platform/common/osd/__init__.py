"""The volume symbol, drawn by us (the look of 3RVX's ClassicCyan skin, which the old
CyanManager ran on Windows): a program of its own (__main__.py, Qt), so its window and
event loop stay out of CyanManager's process. OsdProcess runs it and tells it what to show.
"""
from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import threading

log = logging.getLogger(__name__)


class OsdProcess:
    def __init__(self, env: dict[str, str] | None = None):
        self.env = env or {}
        self._proc: subprocess.Popen | None = None
        self._lock = threading.Lock()

    def start(self) -> None:
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                return
            self._proc = subprocess.Popen(
                [sys.executable, "-m", "cyanmanager.platform.common.osd"],
                stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, text=True,
                env={**os.environ, **self.env})

    def show(self, level: float, muted: bool) -> None:
        self.start()        # again, if it died
        with self._lock:
            try:
                self._proc.stdin.write(json.dumps({"level": level, "muted": muted}) + "\n")
                self._proc.stdin.flush()
            except (BrokenPipeError, OSError, ValueError):
                log.warning("the volume symbol is not running")

    def stop(self) -> None:
        with self._lock:
            p, self._proc = self._proc, None
        if p is None:
            return
        try:
            p.stdin.close()            # it quits when its input ends
            p.wait(3)
        except Exception:
            p.kill()
