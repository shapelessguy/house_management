"""Volume: the steps of the volume keys, and the symbol shown on screen when the volume
changes, in place of the OS's own. The steps are here, as the old CyanManager took them
(fine at the bottom, 5% at the top); reading and setting the volume, and the symbol,
are the platform's "Volume" backend (port.py).

The actions (VOLUME_UP, VOLUME_DOWN, SET_VOLUME, VOLUME_MUTE) work whenever there is a
backend; the service running is the symbol.
"""
from __future__ import annotations

import logging
import threading
from typing import TYPE_CHECKING

from cyanmanager.core.actions import Action, Param

if TYPE_CHECKING:
    from cyanmanager.core.manager import CyanManager
    from .port import VolumeBackend

NAME = "Volume"
log = logging.getLogger(__name__)

# the levels a step goes through, in %
TICKS = (list(range(0, 13)) + list(range(14, 21, 2)) + list(range(22, 35, 3))
         + list(range(38, 51, 4)) + list(range(55, 101, 5)))
SILENT = 0.004        # at or below: muted


def step(level: float, direction: int) -> float:
    """The next level up (direction > 0) or down from `level` (0..1)."""
    cur = min(round(level * 100), 100)
    if direction > 0:
        nxt = next((t for t in TICKS if t > cur), 100)
    else:
        nxt = next((t for t in reversed(TICKS) if t < cur), 0)
    return nxt / 100


class VolumeService:
    name = NAME
    description = "The volume symbol on screen, and the volume keys' steps."
    default_enabled = True

    def __init__(self, cm: "CyanManager", backend: "VolumeBackend | None"):
        self.cm = cm
        self.backend = backend
        self._running = False
        self._lock = threading.Lock()

    # ------------------------------------------------------------ lifecycle

    @property
    def available(self) -> str | None:
        return None if self.backend is not None else "no volume control on this platform yet"

    @property
    def running(self) -> bool:
        return self._running

    def start(self) -> None:
        if self._running or self.backend is None:
            return
        self.backend.start_display()
        self._running = True

    def stop(self) -> None:
        if not self._running:
            return
        self._running = False
        self.backend.stop_display()

    # ------------------------------------------------------------ the volume

    def _need(self) -> "VolumeBackend":
        if self.backend is None:
            raise RuntimeError(self.available)
        return self.backend

    def set(self, level: float) -> float:
        b = self._need()
        level = round(min(max(float(level), 0.0), 1.0), 2)
        with self._lock:
            b.set_level(level)
            muted = b.muted()
            if level <= SILENT and not muted:
                b.set_muted(True)
                muted = True
            elif level > SILENT and muted:
                b.set_muted(False)
                muted = False
        self._show(level, muted)
        return level

    def up(self) -> float:
        return self.set(step(self._need().level(), +1))

    def down(self) -> float:
        return self.set(step(self._need().level(), -1))

    def set_muted(self, muted: bool) -> bool:
        b = self._need()
        with self._lock:
            b.set_muted(muted)
            level = b.level()
        self._show(level, muted)
        return muted

    def toggle_mute(self) -> bool:
        return self.set_muted(not self._need().muted())

    def _show(self, level: float, muted: bool) -> None:
        if self._running:
            try:
                self.backend.show(level, muted)
            except Exception:
                log.exception("volume: the symbol failed")

    # ------------------------------------------------------------ the output

    def outputs(self) -> list[dict]:
        return self._need().outputs()

    def set_output(self, name: str) -> dict:
        """Make the output whose name (or id) holds `name` the default one ("Soundcore",
        "SPDIF-Out": as the old Devices service's Speakers/Headphones)."""
        b = self._need()
        key = name.strip().casefold()
        outs = b.outputs()
        hit = (next((o for o in outs if o["name"].casefold() == key), None)
               or next((o for o in outs if key and key in o["name"].casefold()), None)
               or next((o for o in outs if key and key in o["id"].casefold()), None))
        if hit is None:
            raise ValueError(f"no audio output {name!r}")
        with self._lock:
            if not hit["default"]:
                b.set_output(hit["id"])
            level, muted = b.level(), b.muted()
        self._show(level, muted)
        return hit

    def state(self) -> dict:
        b = self._need()
        return {"level": b.level(), "muted": b.muted(), "device": b.device(), "running": self._running,
                "outputs": b.outputs()}

    # ------------------------------------------------------------ actions, API

    def actions(self) -> list[Action]:
        if self.backend is None:
            return []
        return [
            Action("VOLUME_UP", "Raise the volume one step.", lambda cm, a: self.up()),
            Action("VOLUME_DOWN", "Lower the volume one step.", lambda cm, a: self.down()),
            Action("VOLUME_MUTE", "Mute or unmute.", lambda cm, a: self.toggle_mute()),
            Action("SET_VOLUME", "Set the volume.", lambda cm, a: self.set(a["volume_level"]),
                   (Param("volume_level", "number", "between 0 and 1"),)),
            Action("AUDIO_OUTPUT", "Switch the sound to another output.", lambda cm, a: self.set_output(a["device"]),
                   (Param("device", description="part of the output's name"),)),
        ]

    def add_routes(self, app) -> None:
        from .api import add_routes
        add_routes(app, self)
