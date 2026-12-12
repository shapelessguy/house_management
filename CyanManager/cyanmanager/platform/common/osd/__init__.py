"""The volume symbol, drawn by us on Linux and Windows alike (the look of 3RVX's ClassicCyan
skin, which the old CyanManager ran on Windows): a program of its own (__main__.py, Qt), so its window and
event loop stay out of CyanManager's process. OsdProcess runs it and tells it what to show.

The program keeps the screens' scale it started with, so it quits when the screens change
and OsdProcess starts it again at once, ready for the next change of volume. As a safety net
for a change it does not hear of, OsdProcess also asks `layout` (what the screens look like
now, as text) every POLL_S seconds, and starts it anew when that changed.
"""
from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import threading
import time
from typing import Callable

log = logging.getLogger(__name__)

POLL_S = 10.0
CRASHED_S = 5.0     # it died with an error this soon after starting: wait for the next show()


class OsdProcess:
    def __init__(self, env: dict[str, str] | None = None,
                 layout: Callable[[], str | None] | None = None, poll_s: float = POLL_S):
        self.env = env or {}
        self.layout = layout
        self.poll_s = poll_s
        self._proc: subprocess.Popen | None = None
        self._lock = threading.Lock()
        self._stopped = threading.Event()
        self._poller: threading.Thread | None = None
        self._seen: str | None = None

    def start(self) -> None:
        with self._lock:
            self._stopped.clear()
            if self._proc is None or self._proc.poll() is not None:
                self._spawn()
            if self.layout is not None and (self._poller is None or not self._poller.is_alive()):
                self._poller = threading.Thread(target=self._poll, name="osd-layout", daemon=True)
                self._poller.start()

    def _spawn(self) -> None:
        """Under the lock."""
        self._seen = self._read_layout()
        proc = self._proc = subprocess.Popen(
            [sys.executable, "-m", "cyanmanager.platform.common.osd"],
            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, text=True,
            env={**os.environ, **self.env}, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        threading.Thread(target=self._supervise, args=(proc, time.monotonic()),
                         name="osd-supervise", daemon=True).start()

    def _supervise(self, proc: subprocess.Popen, began: float) -> None:
        code = proc.wait()
        with self._lock:
            if proc is not self._proc or self._stopped.is_set():
                return                      # stopped, or replaced
            if code != 0 and time.monotonic() - began < CRASHED_S:
                log.warning("the volume symbol quit at once (%s); it is tried again when shown", code)
                return
            log.info("the volume symbol starts anew (the screens changed)" if code == 0
                     else "the volume symbol quit (%s); it starts anew", code)
            self._spawn()

    def _read_layout(self) -> str | None:
        if self.layout is None:
            return None
        try:
            return self.layout()
        except Exception:
            return None

    def _poll(self) -> None:
        while not self._stopped.wait(self.poll_s):
            now = self._read_layout()
            if now is None or now == self._seen:
                continue
            with self._lock:
                if self._stopped.is_set():
                    return
                old = self._proc
                log.info("the screens changed: the volume symbol starts anew")
                self._spawn()
            if old is not None:
                old.terminate()

    def show(self, level: float, muted: bool, text: str | None = None, caption: str | None = None) -> None:
        """`level` fills the meter (0..1); `text` is the number (by default, the level in %);
        `caption` a line just below the symbol (the output just switched to), none if left out."""
        self.start()        # again, if it died
        msg = {"level": level, "muted": muted, **({"text": text} if text is not None else {}),
               **({"caption": caption} if caption else {})}
        with self._lock:
            try:
                self._proc.stdin.write(json.dumps(msg) + "\n")
                self._proc.stdin.flush()
            except (BrokenPipeError, OSError, ValueError):
                log.warning("the volume symbol is not running")

    def stop(self) -> None:
        with self._lock:
            self._stopped.set()
            p, self._proc = self._proc, None
        if p is None:
            return
        try:
            p.stdin.close()            # it quits when its input ends
            p.wait(3)
        except Exception:
            p.kill()
