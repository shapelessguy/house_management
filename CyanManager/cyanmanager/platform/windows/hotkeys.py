"""Global hotkeys on Windows, through RegisterHotKey: no helper program (the old CyanManager
ran KeyboardHotkeys.exe and read its presses back from the registry).

A hotkey belongs to the thread that registered it, and arrives in that thread's message
queue: one thread here registers them all and waits for WM_HOTKEY; bind() and release()
hand it their work and wait for the answer. A chord another program holds is refused by
Windows, and said so; a few Win+ chords are the shell's and cannot be had at all.
"""
from __future__ import annotations

import ctypes
import logging
import queue
import threading
from typing import Callable, Mapping

from cyanmanager.services.hotkeys.keys import Chord
from . import win32
from .keys import to_vk

log = logging.getLogger(__name__)


class WindowsHotkeys:
    def __init__(self):
        self._jobs: queue.Queue = queue.Queue()
        self._thread: threading.Thread | None = None
        self._tid = 0
        self._ready = threading.Event()
        self._ids: dict[int, str] = {}           # RegisterHotKey id -> chord id
        self._on_press: Callable[[str], None] | None = None

    # ------------------------------------------------------------ HotkeyBackend

    def bind(self, chords: Mapping[str, Chord], labels: Mapping[str, str],
             on_press: Callable[[str], None]) -> Mapping[str, str | None]:
        return self._run(lambda: self._bind(dict(chords), on_press))

    def release(self) -> None:
        if self._thread is None:
            return
        self._run(self._unbind_all)
        win32.PostThreadMessageW(self._tid, win32.WM_QUIT, 0, 0)
        self._thread.join(5)
        self._thread, self._tid = None, 0
        self._ready.clear()

    # ------------------------------------------------------------ the thread

    def _run(self, job):
        """Do `job` on the hotkey thread and return what it returns."""
        if self._thread is None:
            self._thread = threading.Thread(target=self._loop, name="hotkeys-win32", daemon=True)
            self._thread.start()
            self._ready.wait(5)
        done: dict = {}
        ev = threading.Event()
        self._jobs.put((job, done, ev))
        win32.PostThreadMessageW(self._tid, win32.WM_APP, 0, 0)
        if not ev.wait(10):
            raise RuntimeError("the hotkey thread does not answer")
        if "error" in done:
            raise done["error"]
        return done.get("result")

    def _loop(self) -> None:
        msg = win32.MSG()
        win32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)    # makes this thread's message queue
        self._tid = win32.GetCurrentThreadId()
        self._ready.set()
        while win32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == win32.WM_HOTKEY:
                slug = self._ids.get(int(msg.wParam))
                if slug is not None and self._on_press is not None:
                    try:
                        self._on_press(slug)
                    except Exception:
                        log.exception("hotkey %s", slug)
            elif msg.message == win32.WM_APP:
                while not self._jobs.empty():
                    job, done, ev = self._jobs.get()
                    try:
                        done["result"] = job()
                    except Exception as e:
                        done["error"] = e
                    ev.set()
        self._unbind_all()

    def _unbind_all(self) -> None:
        for hid in list(self._ids):
            win32.UnregisterHotKey(None, hid)
        self._ids = {}

    def _bind(self, chords: dict[str, Chord], on_press) -> dict[str, str | None]:
        self._unbind_all()
        self._on_press = on_press
        out: dict[str, str | None] = {}
        for n, (slug, chord) in enumerate(sorted(chords.items()), start=1):
            try:
                vk, mods = to_vk(chord)
            except KeyError:
                out[slug] = f"Windows has no key {chord.key}"
                continue
            if win32.RegisterHotKey(None, n, mods | win32.MOD_NOREPEAT, vk):
                self._ids[n] = slug
                out[slug] = None
            else:
                err = ctypes.get_last_error()
                out[slug] = ("taken by another program" if err == win32.ERROR_HOTKEY_ALREADY_REGISTERED
                             else f"Windows refused it (error {err})")
        return out
