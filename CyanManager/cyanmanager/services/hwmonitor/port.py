"""What the hardware monitor needs from the OS: each platform provides it as its
"Hardware Monitor" backend."""
from __future__ import annotations

from typing import Protocol

NAME = "Hardware Monitor"


class SensorsBackend(Protocol):
    def read(self) -> tuple[list[dict], list[str]]:
        """Every sensor's value now, and what cannot be read, each said why (a program not
        running...).

        A reading: {"id": stable across readings, "group": "CPU", "GPU", "Memory", "Network",
        "Disk", "Board" or "FPS", "name": as shown, "unit": "%", "°C", "MHz", "W", "RPM", "B",
        "B/s", "fps", "ms"..., "value": a number}. A rate (B/s) is since the last read().
        """
        ...
