"""Sensors: the room's sensor data (CO2, humidity, temperature, ...) as CyanHouse reads it
from the ESP32 boards (GET <CYANHOUSE_URL>/api/controls/sensors, the controls permission),
signed in as this instance (INSTANCE_ID / INSTANCE_TOKEN in .env), like the CyanHouse service.

Asked every loop_every; state() is the last answer, {device: {route: {fields, "at", "stale"}}},
and it goes into /info as "sensors".
"""
from __future__ import annotations

import logging

import requests

from ..base import BaseService

NAME = "Sensors"
log = logging.getLogger(__name__)
TIMEOUT = 3


class SensorsService(BaseService):
    name = NAME
    description = "The room's sensor data from CyanHouse (CO2, humidity, temperature)."
    default_enabled = True
    loop_every = 2.0

    def __init__(self, cm):
        super().__init__(cm)
        self.data: dict | None = None
        self.why = ""

    @property
    def available(self) -> str | None:
        if not (self.env("CYANHOUSE_URL") and self.env("INSTANCE_ID") and self.env("INSTANCE_TOKEN")):
            return "set CYANHOUSE_URL, INSTANCE_ID and INSTANCE_TOKEN in .env"
        return None

    def tick(self) -> None:
        try:
            r = requests.get(f"{self.env('CYANHOUSE_URL').rstrip('/')}/api/controls/sensors",
                             auth=(self.env("INSTANCE_ID"), self.env("INSTANCE_TOKEN")), timeout=TIMEOUT)
            r.raise_for_status()
            self.data, why = r.json(), ""
        except (requests.RequestException, ValueError) as e:
            self.data, why = None, str(e)
        if why != self.why and why:
            log.warning("Sensors: %s", why)
        self.why = why

    def on_stop(self) -> None:
        self.data = None

    def state(self) -> dict | None:
        """The last answer; None while off or CyanHouse does not answer."""
        return self.data if self.running else None
