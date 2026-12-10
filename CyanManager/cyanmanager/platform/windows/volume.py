"""The volume on Windows: the default output through the Core Audio API (pycaw, as the old
CyanManager), and our symbol (common/osd), as on Linux: it used to be 3RVX's.

Every change of the default output's volume, whoever makes it (the keys, Windows' own
slider, an application), comes as an event (IAudioEndpointVolumeCallback) and shows the
symbol. The events are the output's own: a watcher looks at which output is the default
every POLL_S seconds and listens to the new one when it changed.

Windows' own flyout shows only for the volume keys, and the profiles bind those to
VOLUME_UP / VOLUME_DOWN through RegisterHotKey: Windows never sees the presses.

The curve (level -> dB) is Windows' own, each output's: read off it (Windows says the dB of
any level) the first time it is asked for, muted for the ~10 ms it takes, then kept.
"""
from __future__ import annotations

import bisect
import logging
import threading
import time
import warnings
from typing import Callable

from ..common.osd import OsdProcess

log = logging.getLogger(__name__)
POLL_S = 1.0        # how often the watcher looks at which output is the default
CURVE_POINTS = 100  # the levels the curve is read at: (i / 100)^2, close together low down
QUIET_S = 0.3       # the volume's events, while and just after the curve is read: not shown


def read_curve(endpoint) -> list[tuple[float, float]]:
    """[(level, dB)] rising: what Windows says each level takes off, on this output. Muted
    while it is read; the level and the mute as they were after."""
    level, muted = endpoint.GetMasterVolumeLevelScalar(), endpoint.GetMute()
    endpoint.SetMute(1, None)
    try:
        out = []
        for i in range(CURVE_POINTS + 1):
            x = (i / CURVE_POINTS) ** 2
            endpoint.SetMasterVolumeLevelScalar(x, None)
            out.append((x, float(endpoint.GetMasterVolumeLevel())))
        return out
    finally:
        endpoint.SetMasterVolumeLevelScalar(level, None)
        endpoint.SetMute(muted, None)


def decibels_on(points: list[tuple[float, float]], level: float) -> float:
    """The dB at `level` on a read curve (straight between two points): -inf at 0, nothing."""
    if level <= 0:
        return float("-inf")
    xs = [x for x, _ in points]
    j = min(max(bisect.bisect_left(xs, level), 1), len(xs) - 1)
    (a, da), (b, db) = points[j - 1], points[j]
    return min(0.0, da + (level - a) / (b - a) * (db - da))


def _speakers():
    from pycaw.pycaw import AudioUtilities
    from . import win32
    win32.com_init()           # on the calling thread
    with warnings.catch_warnings():     # pycaw warns about properties some drivers lack
        warnings.simplefilter("ignore")
        return AudioUtilities.GetSpeakers()


_Callback = None


def _listen(speakers, on_change: Callable[[float, bool], None]) -> Callable[[], None]:
    """Calls on_change(level, muted) on every change of `speakers`' volume; returns what
    stops it. Windows calls it on a thread of its own."""
    global _Callback
    if _Callback is None:
        from comtypes import COMObject
        from pycaw.pycaw import IAudioEndpointVolumeCallback

        class Callback(COMObject):
            _com_interfaces_ = [IAudioEndpointVolumeCallback]

            def __init__(self, fn):
                super().__init__()
                self.fn = fn

            def OnNotify(self, pNotify):
                d = pNotify.contents
                try:
                    self.fn(float(d.fMasterVolume), bool(d.bMuted))
                except Exception:
                    log.exception("volume: a change of the volume")

        _Callback = Callback
    endpoint = speakers.EndpointVolume
    callback = _Callback(on_change)
    endpoint.RegisterControlChangeNotify(callback)
    return lambda: endpoint.UnregisterControlChangeNotify(callback)


class WindowsVolume:
    def __init__(self, osd: OsdProcess | None = None):
        self.osd = osd or OsdProcess()
        self._watcher: threading.Thread | None = None
        self._stop = threading.Event()
        self._last: tuple | None = None
        self._curves: dict[str, list[tuple[float, float]]] = {}    # output id -> its curve, read
        self._curve_now: tuple[float, list] | None = None          # (when, the default's): asked often
        self._curve_lock = threading.Lock()
        self._quiet_until = 0.0
        # a change made elsewhere (OS level, muted): the Volume service shows it on its own scale
        self.on_change = None

    # ------------------------------------------------------------ the volume

    def level(self) -> float:
        return float(_speakers().EndpointVolume.GetMasterVolumeLevelScalar())

    def set_level(self, level: float) -> None:
        _speakers().EndpointVolume.SetMasterVolumeLevelScalar(float(level), None)

    def decibels_at(self, level: float) -> float:
        """Windows' own dB at `level`, on the default output."""
        return decibels_on(self._curve(), level)

    def _curve(self) -> list[tuple[float, float]]:
        with self._curve_lock:
            now = time.monotonic()
            if self._curve_now is not None and now - self._curve_now[0] < 1.0:
                return self._curve_now[1]
            sp = _speakers()
            points = self._curves.get(sp.id)
            if points is None:
                self._quiet_until = float("inf")
                try:
                    points = self._curves[sp.id] = read_curve(sp.EndpointVolume)
                finally:
                    self._quiet_until = time.monotonic() + QUIET_S
                log.info("volume: %s's curve, read: %.1f dB at 1%%, %.1f dB at 10%%, %.1f dB at 50%%",
                         sp.FriendlyName, decibels_on(points, 0.01), decibels_on(points, 0.1), decibels_on(points, 0.5))
            self._curve_now = (now, points)
            return points

    def muted(self) -> bool:
        return bool(_speakers().EndpointVolume.GetMute())

    def set_muted(self, muted: bool) -> None:
        _speakers().EndpointVolume.SetMute(1 if muted else 0, None)

    def device(self) -> str:
        return _speakers().FriendlyName

    def outputs(self) -> list[dict]:
        from pycaw.constants import DEVICE_STATE, EDataFlow
        from pycaw.pycaw import AudioUtilities
        default = _speakers().id
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            devices = AudioUtilities.GetAllDevices(EDataFlow.eRender.value, DEVICE_STATE.ACTIVE.value)
        return [{"id": d.id, "name": d.FriendlyName or d.id, "default": d.id == default} for d in devices]

    def set_output(self, output_id: str) -> None:
        from pycaw.constants import ERole
        from pycaw.pycaw import AudioUtilities
        from . import win32
        win32.com_init()
        AudioUtilities.SetDefaultDevice(output_id, [ERole.eConsole, ERole.eMultimedia, ERole.eCommunications])

    # ------------------------------------------------------------ the symbol

    def start_display(self) -> None:
        if self._watcher is not None and self._watcher.is_alive():
            return
        self.osd.start()
        self._stop.clear()
        self._watcher = threading.Thread(target=self._watch, name="volume-watch", daemon=True)
        self._watcher.start()

    def stop_display(self) -> None:
        self._stop.set()
        w, self._watcher = self._watcher, None
        if w is not None:
            w.join(5)
        self.osd.stop()

    def show(self, level: float, muted: bool, text: str | None = None) -> None:
        self.osd.show(level, muted, text)

    def _changed(self, level: float, muted: bool) -> None:
        now = (round(level, 3), muted)
        if time.monotonic() < self._quiet_until:     # the curve being read: the volume is as it was
            return
        if now == self._last:          # a channel's own volume: nothing to see
            return
        self._last = now
        (self.on_change or self.osd.show)(level, muted)

    def _watch(self) -> None:
        """Listens to the default output's events; to the new one's when it changes, and shows
        its volume then (as Linux, where the output is part of what is followed)."""
        current, unlisten, failed = None, None, False
        while True:
            try:
                sp = _speakers()
                if sp.id != current:
                    if unlisten is not None:
                        unlisten()
                    unlisten, first = _listen(sp, self._changed), current is None
                    current = sp.id
                    self._last = None
                    if not first:
                        ep = sp.EndpointVolume
                        self._changed(float(ep.GetMasterVolumeLevelScalar()), bool(ep.GetMute()))
                failed = False
            except Exception:
                if not failed:              # said once, until it works again
                    log.exception("volume: cannot follow the default output")
                failed = True
            if self._stop.wait(POLL_S):
                break
        if unlisten is not None:
            try:
                unlisten()
            except Exception:
                pass
