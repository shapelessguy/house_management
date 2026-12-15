"""Volume: CyanManager's own volume levels, 0 (mute) to N, each one a dB the profile keeps
(levels.py), so a level is as loud on every OS; and the symbol shown when the volume changes,
in place of the OS's own. Reading and setting the OS's volume, its curve (OS level <-> dB) and
the symbol are the platform's "Volume" backend (port.py).

The keys go one level up or down. A change made elsewhere (the OS's slider, an application)
may land between two levels: it is shown as the nearest one, and the keys go on from where it
is. 0..1 (SET_VOLUME, the phone's slider) is the nearest level.

The levels are calibrated on the Devices page: each one tried (try_db: the volume set there, a
tone played), moved, saved (put_levels). The profile keeps only their dB: each OS turns them
into its own levels as it runs (levels.OsMap), on its curve for the output playing.

The actions (VOLUME_UP, VOLUME_DOWN, SET_VOLUME, VOLUME_MUTE) work whenever there is a
backend; the service running is the symbol.
"""
from __future__ import annotations

import io
import logging
import math
import struct
import threading
import time
import wave
from typing import TYPE_CHECKING

from cyanmanager.core.actions import Action, Param

from . import levels as lv

if TYPE_CHECKING:
    from cyanmanager.core.manager import CyanManager
    from cyanmanager.services.ports import SoundBackend
    from .port import VolumeBackend

NAME = "Volume"
SILENT = 0.004        # the service off: a volume set at or below it mutes
log = logging.getLogger(__name__)


def tone_wav(seconds: float = 0.6, freq: float = 440.0, amplitude: float = 0.25, rate: int = 44100) -> bytes:
    """A soft sine, faded in and out: what a level sounds like."""
    n, fade = int(rate * seconds), int(rate * 0.03)
    frames = bytearray()
    for i in range(n):
        env = min(1.0, i / fade, (n - 1 - i) / fade)
        frames += struct.pack("<h", int(32767 * amplitude * env * math.sin(2 * math.pi * freq * i / rate)))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(bytes(frames))
    return buf.getvalue()


class VolumeService:
    name = NAME
    description = "On-screen volume and its levels."
    default_enabled = True

    def __init__(self, cm: "CyanManager", backend: "VolumeBackend | None", sound: "SoundBackend | None" = None):
        self.cm = cm
        self.backend = backend
        self.sound = sound
        self._running = False
        self._lock = threading.Lock()
        self._map: tuple[float, tuple, lv.OsMap] | None = None     # (when, the dB, the map): asked often
        self.listeners: list = []          # f(OS level, muted) on every change of the volume, while running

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
        self.backend.on_change = self._changed_elsewhere
        self.backend.start_display()
        self._running = True
        self._hotkeys_again()

    def stop(self) -> None:
        if not self._running:
            return
        self._running = False
        self.backend.stop_display()
        self.backend.on_change = None
        self._hotkeys_again()

    def _hotkeys_again(self) -> None:
        """The volume keys' actions come and go with the service: the hotkeys grab them, or let
        them go to the OS."""
        hotkeys = getattr(self.cm, "hotkeys", None)
        if hotkeys is not None:
            try:
                hotkeys.sync()
            except Exception:
                log.exception("volume: the hotkeys could not be told")

    # ------------------------------------------------------------ the levels

    def _need(self) -> "VolumeBackend":
        if self.backend is None:
            raise RuntimeError(self.available)
        return self.backend

    def _saved(self) -> dict:
        saved = self.cm.store.section(lv.SECTION, None)
        return saved if isinstance(saved, dict) else {}

    def levels(self) -> lv.Levels:
        """The profile's levels (their dB); evenly spaced ones when it has none (or none that can be)."""
        try:
            return lv.Levels(lv.check(self._saved().get("levels")))
        except ValueError:
            return lv.Levels(lv.evenly())

    def put_levels(self, dbs) -> dict:
        """The levels' dB, saved: all the profile keeps of the volume."""
        dbs = lv.check(dbs)
        self.cm.store.put_section(lv.SECTION, {"levels": dbs})
        self._map = None
        return self.calibration()

    def os_map(self) -> lv.OsMap:
        """The levels on this OS's curve, for the output playing now (looked at again after a second)."""
        dbs, now = tuple(self.levels().dbs), time.monotonic()
        if self._map is not None and self._map[1] == dbs and now - self._map[0] < 1.0:
            return self._map[2]
        os = [max(self._os_level(d), 1e-6) for d in dbs]
        for i in range(1, len(os)):                  # rising, however close two levels' dB are
            os[i] = max(os[i], os[i - 1] + 1e-6)
        m = lv.OsMap(os)
        self._map = (now, dbs, m)
        return m

    def _os_level(self, db: float) -> float:
        return lv.os_level(db, self._need().decibels_at)

    def _db_now(self) -> float:
        b = self._need()
        return b.decibels_at(b.level())

    def current(self) -> int:
        return self.os_map().nearest(self._need().level())

    # ------------------------------------------------------------ the volume

    def go(self, n: int) -> int:
        """To level n (0: mute)."""
        b, m = self._need(), self.os_map()
        n = max(0, min(int(n), m.count))
        with self._lock:
            b.set_level(m.at(n))
            muted = b.muted()
            if n == 0 and not muted:
                b.set_muted(True)
                muted = True
            elif n > 0 and muted:
                b.set_muted(False)
                muted = False
        self._show(n, m.count, muted)
        return n

    def go_on(self, n: int) -> int:
        """A level, only while the service runs (off, the volume is the OS's own)."""
        if not self._running:
            raise RuntimeError("the Volume service is off: the volume has no levels")
        return self.go(n)

    def set(self, level: float) -> float:
        """0..1 -> the nearest level, returned as 0..1; the service off, the OS's own volume as it is."""
        if not self._running:
            return self._set_os(level)
        m = self.os_map()
        return self.go(m.of_fraction(level)) / m.count

    def _set_os(self, level: float) -> float:
        b = self._need()
        level = round(min(max(float(level), 0.0), 1.0), 3)
        with self._lock:
            b.set_level(level)
            if level <= SILENT and not b.muted():
                b.set_muted(True)
            elif level > SILENT and b.muted():
                b.set_muted(False)
        return level

    def up(self) -> int:
        return self.go(self.os_map().above(self._need().level()))

    def down(self) -> int:
        return self.go(self.os_map().below(self._need().level()))

    def set_muted(self, muted: bool) -> bool:
        b = self._need()
        with self._lock:
            b.set_muted(muted)
        m = self.os_map()
        self._show(m.nearest(b.level()), m.count, muted)
        return muted

    def toggle_mute(self) -> bool:
        return self.set_muted(not self._need().muted())

    def _show(self, n: int, count: int, muted: bool) -> None:
        if self._running:
            try:
                self.backend.show(n / count, muted, str(n))
            except Exception:
                log.exception("volume: the symbol failed")

    def _changed_elsewhere(self, os_level: float, muted: bool) -> None:
        m = self.os_map()
        self._show(m.nearest(os_level), m.count, muted)
        for f in list(self.listeners):
            try:
                f(os_level, muted)
            except Exception:
                log.exception("volume: a listener failed")

    # ------------------------------------------------------------ calibration

    def calibration(self) -> dict:
        """The levels' dB and the OS level each one is here, on the output playing (in %)."""
        b, levels, m = self._need(), self.levels(), self.os_map()
        return {"levels": levels.dbs, "os": [round(100 * x, 2) for x in m.os], "running": self._running,
                "current": m.nearest(b.level()), "steps": m.count, "db": _finite(self._db_now()), "muted": b.muted(),
                "floor": lv.FLOOR, "min_count": lv.MIN_COUNT, "max_count": lv.MAX_COUNT,
                "has_sound": self.sound is not None, "outputs": b.outputs(), "os_name": self.cm.platform.key}

    def try_db(self, db: float, n: int | None = None) -> dict:
        """The volume set where `db` is (a level being calibrated, saved or not), and a tone played."""
        b = self._need()
        db = float(db)
        if math.isnan(db) or not lv.FLOOR <= db <= 0:
            raise ValueError(f"a level's dB is from {lv.FLOOR:g} to 0")
        with self._lock:
            b.set_level(self._os_level(db))
            if b.muted():
                b.set_muted(False)
        m = self.os_map()
        self._show(m.nearest(self._os_level(db)) if n is None else max(0, min(int(n), m.count)), m.count, False)
        if self.sound is not None:
            self.sound.play_wav(tone_wav())
        return {"db": db, "os": round(100 * self._os_level(db), 2)}

    # ------------------------------------------------------------ the output

    def outputs(self) -> list[dict]:
        return self._need().outputs()

    def set_output(self, name: str) -> dict:
        """Make the output whose name (or id) holds `name` the default one ("Soundcore",
        "SPDIF-Out": as the old Devices service's Speakers/Headphones)."""
        b = self._need()
        key = name.strip().casefold()
        outs = b.outputs()
        hit = (next((o for o in outs if o["id"] == name), None)
               or next((o for o in outs if o["name"].casefold() == key), None)
               or next((o for o in outs if key and key in o["name"].casefold()), None)
               or next((o for o in outs if key and key in o["id"].casefold()), None))
        if hit is None:
            raise ValueError(f"no audio output {name!r}")
        with self._lock:
            if not hit["default"]:
                b.set_output(hit["id"])
            muted = b.muted()
        m = self.os_map()
        self._show(m.nearest(b.level()), m.count, muted)
        return hit

    def state(self) -> dict:
        b = self._need()
        out = {"muted": b.muted(), "device": b.device(), "running": self._running, "outputs": b.outputs()}
        if not self._running:                # no levels: the OS's own volume
            return {"level": round(b.level(), 3), "step": None, "steps": None, **out}
        m = self.os_map()
        n = m.nearest(b.level())
        return {"level": n / m.count, "step": n, "steps": m.count, **out}

    # ------------------------------------------------------------ actions, API

    def actions_off(self) -> tuple[str, ...]:
        """The keys' actions, not offered while the service is off."""
        return () if self._running or self.backend is None else ("VOLUME_UP", "VOLUME_DOWN", "VOLUME_MUTE")

    def actions(self) -> list[Action]:
        """The keys' actions only while the service runs: off, the hotkeys let the volume keys go
        to the OS, with its own steps and symbol. SET_VOLUME (the phone) then sets the OS's own volume."""
        if self.backend is None:
            return []
        out = [
            Action("SET_VOLUME", "Set the volume to the nearest level." if self._running else
                   "Set the system volume (the Volume service is off: no levels).",
                   lambda cm, a: self.set(a["volume_level"]), (Param("volume_level", "number", "between 0 and 1"),)),
            Action("AUDIO_OUTPUT", "Switch the sound to another output.", lambda cm, a: self.set_output(a["device"]),
                   (Param("device", description="part of the output's name"),)),
        ]
        if self._running:
            out = [
                Action("VOLUME_UP", "Raise the volume one level.", lambda cm, a: self.up()),
                Action("VOLUME_DOWN", "Lower the volume one level.", lambda cm, a: self.down()),
                Action("VOLUME_MUTE", "Mute or unmute.", lambda cm, a: self.toggle_mute()),
            ] + out
        return out

    def add_routes(self, app) -> None:
        from .api import add_routes
        add_routes(app, self)


def _finite(x: float) -> float | None:
    return round(x, 2) if math.isfinite(x) else None
