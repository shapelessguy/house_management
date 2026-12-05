"""The volume on Windows: the default output through the Core Audio API (pycaw, as the old
CyanManager), and 3RVX for the symbol, as before: it hides Windows' own flyout and shows
its ClassicCyan skin on every change of the volume, whoever makes it -- show() has
nothing to do. It is bundled (3rvx/, its Settings.xml beside it: portable).
"""
from __future__ import annotations

import logging
import os
import subprocess
import warnings
from pathlib import Path

import psutil

from . import curve

from . import win32

log = logging.getLogger(__name__)
RVX = Path(__file__).parent / "3rvx" / "3RVX.exe"


def _speakers():
    from pycaw.pycaw import AudioUtilities
    win32.com_init()           # on the calling thread
    with warnings.catch_warnings():     # pycaw warns about properties some drivers lack
        warnings.simplefilter("ignore")
        return AudioUtilities.GetSpeakers()


class WindowsVolume:
    def __init__(self):
        self._rvx: subprocess.Popen | None = None

    # ------------------------------------------------------------ the volume

    def level(self) -> float:
        return float(_speakers().EndpointVolume.GetMasterVolumeLevelScalar())

    def set_level(self, level: float) -> None:
        _speakers().EndpointVolume.SetMasterVolumeLevelScalar(float(level), None)

    def decibels_at(self, level: float) -> float:
        return curve.decibels_at(level)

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
        win32.com_init()
        AudioUtilities.SetDefaultDevice(output_id, [ERole.eConsole, ERole.eMultimedia, ERole.eCommunications])

    # ------------------------------------------------------------ the symbol: 3RVX

    @staticmethod
    def _running() -> list[psutil.Process]:
        out = []
        for p in psutil.process_iter(["name", "exe"]):
            if (p.info["name"] or "").lower() == "3rvx.exe":
                out.append(p)
        return out

    def start_display(self) -> None:
        if self._running():          # one already (the old CyanManager's): it does the job
            return
        if not RVX.exists():
            raise RuntimeError(f"3RVX is missing: {RVX}")
        self._rvx = subprocess.Popen([str(RVX)], cwd=RVX.parent,
                                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

    def stop_display(self) -> None:
        p, self._rvx = self._rvx, None
        if p is None:
            return
        # 3RVX starts a second process of itself: end every one from our folder
        for q in self._running():
            try:
                if os.path.normcase(q.info["exe"] or "") == os.path.normcase(str(RVX)):
                    q.terminate()
            except psutil.Error:
                pass
        try:
            p.wait(3)
        except subprocess.TimeoutExpired:
            p.kill()

    def show(self, level: float, muted: bool) -> None:
        pass
