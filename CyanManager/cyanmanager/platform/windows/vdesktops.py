"""Virtual desktops (Win+Ctrl+arrows), through pyvda: Windows' own API cannot move another
program's window to a desktop, so pyvda calls the shell's internal one (it follows the
Windows 10 and 11 builds). The old CyanManager had no virtual desktops at all.

Without pyvda, or where it does not work, there is one desktop and windows stay on it.
A Windows window is on one desktop or pinned to all of them: never on two of several.
"""
from __future__ import annotations

import logging
import threading

from cyanmanager.core.models import VirtualDesktop
from . import win32

log = logging.getLogger(__name__)
SINGLE = "single"        # the one desktop's id, without pyvda


class VirtualDesktops:
    def __init__(self):
        self._local = threading.local()
        self._pyvda = None
        self._why: str | None = None
        try:
            import pyvda
            self._pyvda = pyvda
        except Exception as e:           # not installed, or this Windows build is not known to it
            self._why = f"{e.__class__.__name__}: {e}"
            log.warning("virtual desktops off: %s", self._why)

    @property
    def available(self) -> bool:
        return self._pyvda is not None

    def _ready(self):
        if not getattr(self._local, "com", False):   # pyvda's COM objects, on this thread too
            win32.com_init()
            self._local.com = True
        return self._pyvda

    # ------------------------------------------------------------ reading

    def list(self) -> tuple[list[VirtualDesktop], str]:
        """The desktops and the current one's id."""
        v = self._ready()
        if v is None:
            return [VirtualDesktop(SINGLE, 1, "Desktop 1")], SINGLE
        try:
            out = []
            for d in v.get_virtual_desktops():
                name = ""
                try:
                    name = d.name
                except Exception:          # Windows 10 has no names
                    pass
                out.append(VirtualDesktop(str(d.id), int(d.number), name or f"Desktop {d.number}"))
            return out, str(v.VirtualDesktop.current().id)
        except Exception as e:
            log.warning("virtual desktops not read: %s", e)
            return [VirtualDesktop(SINGLE, 1, "Desktop 1")], SINGLE

    def of_window(self, hwnd: int, current: str) -> tuple[str, ...]:
        """The desktops a window is on: () when pinned to all of them."""
        v = self._ready()
        if v is None:
            return (SINGLE,)
        try:
            view = v.AppView(hwnd)
            if view.is_pinned():
                return ()
            return (str(view.desktop_id),)
        except Exception:                  # not a window the shell tracks (some tool windows)
            return (current,)

    # ------------------------------------------------------------ changing

    def put(self, hwnd: int, desktop_ids: list[str]) -> None:
        """On these desktops: [] or every one there is: pinned to all; several of them: the first
        (a Windows window is on one desktop or on all, never on some)."""
        v = self._ready()
        if v is None:
            return
        view = v.AppView(hwnd)
        every = {str(d.id) for d in v.get_virtual_desktops()}
        if not desktop_ids or every <= set(desktop_ids):     # every desktop there is: pinned
            if not view.is_pinned():
                view.pin()
            return
        if view.is_pinned():
            view.unpin()
        target = self._find(desktop_ids[0])
        if target is not None:
            view.move(target)

    def switch(self, desktop_id: str) -> None:
        v = self._ready()
        if v is None:
            return
        d = self._find(desktop_id)
        if d is None:
            raise KeyError(f"no desktop {desktop_id}")
        d.go()

    def create(self, name: str) -> str:
        v = self._ready()
        if v is None:
            raise RuntimeError("virtual desktops need pyvda (pip install pyvda)")
        d = v.VirtualDesktop.create()
        try:
            d.rename(name)
        except Exception:                  # Windows 10: no names
            pass
        return str(d.id)

    def _find(self, desktop_id: str):
        for d in self._pyvda.get_virtual_desktops():
            if str(d.id) == desktop_id:
                return d
        return None
