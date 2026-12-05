"""Timer: the old CyanManager's SHOW_ALARM. A small window: type a time, Enter starts it, and
when it ends the alarm rings (RING_ALARM, the Desk's sound). The window is the platform's."""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from cyanmanager.core.actions import Action
from ..base import BaseService

if TYPE_CHECKING:
    from .port import TimerBackend

NAME = "Timer"
log = logging.getLogger(__name__)


class TimerService(BaseService):
    name = NAME
    description = "SHOW_ALARM's countdown: when it ends, the alarm rings."
    default_enabled = True

    def __init__(self, cm, backend: "TimerBackend | None"):
        super().__init__(cm)
        self.backend = backend

    @property
    def available(self) -> str | None:
        return None if self.backend is not None else "no timer window on this platform yet"

    def on_start(self) -> None:
        self.backend.start(self._ring)

    def on_stop(self) -> None:
        self.backend.stop()

    def _ring(self) -> None:
        log.info("timer: time's up")
        self.cm.services.try_action("RING_ALARM")

    def show(self) -> None:
        if not self.running:
            raise RuntimeError("the Timer service is off")
        self.backend.show()

    def actions(self) -> list[Action]:
        return [Action("SHOW_ALARM", "Open the alarm timer.", lambda cm, a: self.show())]
