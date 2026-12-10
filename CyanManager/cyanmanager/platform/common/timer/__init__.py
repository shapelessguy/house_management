"""The Timer (the old CyanManager's SHOW_ALARM), drawn by us in Qt: a program of its own
(__main__.py), so its windows and event loop stay out of CyanManager's process. TimerProcess
runs it, opens a timer in it, and calls back when one rings.
"""
from __future__ import annotations

import logging
import os
import subprocess
import sys
import threading
from typing import Callable

log = logging.getLogger(__name__)
GAP = 12            # px between the pointer and a timer's top edge


class TimerProcess:
    def __init__(self, env: dict[str, str] | None = None, place: Callable[[int, str], None] | None = None,
                 lend_focus: Callable[[], None] | None = None):
        """place(pid, title): put that window of the program right below the pointer, where
        the program cannot (an X11 window on Wayland); None: it places them itself.
        lend_focus(): called right before a timer opens, to let the program take the focus
        (Windows gives it only to the process the hotkey came to)."""
        self.env = env or {}
        self.place = place
        self.lend_focus = lend_focus
        self._proc: subprocess.Popen | None = None
        self._ring: Callable[[], None] | None = None
        self._lock = threading.Lock()

    def start(self, ring: Callable[[], None]) -> None:
        """Running from now on (the first timer then opens at once); `ring` when one ends."""
        self._ring = ring
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                return
            self._proc = p = subprocess.Popen(
                [sys.executable, "-m", "cyanmanager.platform.common.timer"],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                env={**os.environ, **self.env})
        threading.Thread(target=self._read, args=(p,), name="timer", daemon=True).start()

    def _read(self, p: subprocess.Popen) -> None:
        for line in p.stdout:
            cmd, _, arg = line.strip().partition(" ")
            if cmd == "ring" and self._ring is not None:
                try:
                    self._ring()
                except Exception:
                    log.exception("the timer's ring failed")
            elif cmd == "opened" and self.place is not None:
                threading.Thread(target=self._place, args=(p, arg), daemon=True).start()

    def _place(self, p: subprocess.Popen, title: str) -> None:
        try:
            self.place(p.pid, title)
        except Exception as e:
            log.warning("the timer could not be put below the pointer: %s", e)
        with self._lock:
            if self._proc is p:
                p.stdin.write(f"reveal {title}\n")
                p.stdin.flush()

    def show(self) -> None:
        if self._ring is None:
            raise RuntimeError("the timer is not running")
        self.start(self._ring)        # again, if it died
        if self.lend_focus is not None:
            try:
                self.lend_focus()
            except Exception as e:
                log.info("the timer may open without the focus: %s", e)
        with self._lock:
            self._proc.stdin.write("show place\n" if self.place else "show\n")
            self._proc.stdin.flush()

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
