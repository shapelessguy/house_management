"""CyanHouse: the room's lights, the strips, the ceiling light, the Z906 and the TV, through
CyanHouse's Room actuator (POST <CYANHOUSE_URL>/api/controls/room/<topic> {"command"}),
signed in as this instance (INSTANCE_ID / INSTANCE_TOKEN in .env). No OS in it.

An action only queues its command: one worker sends them in order, so a key never waits
for the network. send(wait=True) is for a caller that must know it went (the session's end).
"""
from __future__ import annotations

import logging
import queue

import requests

from cyanmanager.core.actions import Action
from ..base import BaseService

NAME = "CyanHouse"
log = logging.getLogger(__name__)
TIMEOUT = 5

# action -> (topic, command, what it does)
COMMANDS = {
    "LIGHTS_ON": ("lights", "on", "Turn on the UV/plant lights."),
    "LIGHTS_OFF": ("lights", "off", "Turn off the UV/plant lights."),
    "LIGHTS_AUTO": ("lights", "auto", "Set the UV/plant lights to their automatic schedule."),
    "TOP_POWER": ("top", "w", "Toggle the ceiling light's power."),
    "TOP_RGB": ("top", "rgb", "Toggle the ceiling light's RGB LED mode."),
    "TOP_BRIGHT_PLUS": ("top", "bright+", "Make the ceiling light brighter."),
    "TOP_BRIGHT_MINUS": ("top", "bright-", "Make the ceiling light dimmer."),
    "TOP_COLD_PLUS": ("top", "cold+", "Make the ceiling light's white colder."),
    "TOP_COLD_LESS": ("top", "cold-", "Make the ceiling light's white warmer."),
    "TOP_COL_LOOP": ("top", "col_loop", "Cycle the ceiling light through its colours."),
    "TOP_COL_CHANGE": ("top", "col_change", "Change the ceiling light's colour."),
    "TOP_HEART": ("top", "heart", "Set the ceiling light to the favourite theme."),
    "TURN_ON_STRIPS": ("strips", "on", "Turn on the LED strips."),
    "TURN_OFF_STRIPS": ("strips", "off", "Turn off the LED strips."),
    "AUDIO_POWER": ("audio", "on/off", "Toggle the power of the Logitech Z906 audio system."),
    "AUDIO_LEVEL": ("audio", "level", "Press the Z906's level button."),
    "AUDIO_EFFECT": ("audio", "effect", "Press the Z906's effect button."),
    "TV_POWER": ("tv", "power", "Toggle the power of the Hisense TV."),
    "TV_OK": ("tv", "ok", "Press OK on the Hisense TV."),
}


class CyanHouseService(BaseService):
    name = NAME
    description = "The room's lights, strips, audio system and TV, through CyanHouse."
    default_enabled = True
    loop_every = 0.0

    def __init__(self, cm):
        super().__init__(cm)
        self._queue: queue.Queue = queue.Queue()
        self.last: dict | None = None

    @property
    def available(self) -> str | None:
        if not (self.env("CYANHOUSE_URL") and self.env("INSTANCE_ID") and self.env("INSTANCE_TOKEN")):
            return "set CYANHOUSE_URL, INSTANCE_ID and INSTANCE_TOKEN in .env"
        return None

    def credentials(self) -> tuple[str, str]:
        return self.env("INSTANCE_ID"), self.env("INSTANCE_TOKEN")

    def url(self) -> str:
        return self.env("CYANHOUSE_URL").rstrip("/")

    def send(self, topic: str, command: str, wait: bool = False, timeout: float = TIMEOUT) -> None:
        """Send a command to the Room actuator: queued, or now (raising if it fails) with wait."""
        if wait:
            self._post(topic, command, timeout)
            return
        if not self._running:
            raise RuntimeError("CyanHouse is off")
        self._queue.put((topic, command))

    def _post(self, topic: str, command: str, timeout: float = TIMEOUT) -> None:
        r = requests.post(f"{self.url()}/api/controls/room/{topic}", json={"command": command},
                          auth=self.credentials(), timeout=timeout)
        self.last = {"topic": topic, "command": command, "status": r.status_code}
        r.raise_for_status()

    def tick(self) -> None:
        try:
            item = self._queue.get(timeout=0.5)
        except queue.Empty:
            return
        if item is None:
            return
        try:
            self._post(*item)
        except requests.RequestException as e:
            log.warning("CyanHouse %s %s: %s", *item, e)

    def on_stop(self) -> None:
        self._queue.put(None)

    def actions(self) -> list[Action]:
        out = [Action(name, desc, lambda cm, a, t=topic, c=cmd: self.send(t, c))
               for name, (topic, cmd, desc) in COMMANDS.items()]
        from cyanmanager.core.actions import Param
        out.append(Action("CYANHOUSE", "Send any command to one of CyanHouse's room devices.",
                          lambda cm, a: self.send(a["topic"], a["command"]),
                          (Param("topic", description="lights, top, strips, audio or tv"),
                           Param("command", description="the device's command, as CyanHouse takes it"))))
        return out
