"""Cyan Launcher: keeps the CyanLauncherManager helper running while on, as the old
CyanManager did; any other program can be kept the same way ("Program"). The program is
found on the PATH or in the tools folders, the platform's own included (the Programs backend).
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING

from cyanmanager.core.actions import Param
from ..base import BaseService

if TYPE_CHECKING:
    from ..ports import Child, ProgramsBackend

NAME = "Cyan Launcher"
log = logging.getLogger(__name__)


class LauncherService(BaseService):
    name = NAME
    description = "Keeps the Cyan Launcher (or another helper program) running."
    default_enabled = False
    loop_every = 5.0
    settings = (Param("Program", "string", "its name or path", default="CyanLauncherManager"),)

    def __init__(self, cm, programs: "ProgramsBackend | None"):
        super().__init__(cm)
        self.programs = programs
        self._own: "Child | None" = None

    def _exe(self) -> str | None:
        p = self.setting("Program") or ""
        if Path(p).is_absolute():
            return p if Path(p).exists() else None
        return self.programs.find(p) if self.programs and p else None

    @property
    def available(self) -> str | None:
        if self.programs is None:
            return "cannot start programs on this platform yet"
        return None if self._exe() else f"{self.setting('Program')} not found (PATH or tools/)"

    def tick(self) -> None:
        exe = self._exe()
        if exe and not self.programs.running(exe):
            log.info("Cyan Launcher: starting %s", exe)
            self._own = self.programs.spawn([exe])

    def on_stop(self) -> None:
        exe = self._exe()
        if exe:
            self.programs.kill(self.programs.running(exe))
        self._own = None
