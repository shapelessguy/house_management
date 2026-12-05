"""A screen's id, the same from every backend: built from what the monitor says it is."""
from __future__ import annotations

import re


def display_id(manufacturer: str, model: str, serial: str, connector: str) -> str:
    """Stable across ports and OSes when the monitor reports who it is (EDID)."""
    parts = [p for p in (manufacturer, model, serial) if p]
    raw = "-".join(parts) if parts else connector
    return re.sub(r"[^a-z0-9]+", "-", raw.lower()).strip("-")
