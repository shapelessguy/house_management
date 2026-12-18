"""A monitor's inputs by DDC/CI (VCP 60, Input Source), as MCCS numbers them: shared by
linux_kde/ddc.py and windows/ddc.py.

A monitor says which inputs it has in its capabilities ("60(01 03 0F)"); many (the HKC 24N1A)
leave VCP 60 out of them yet switch by it: then the usual ones are offered.
"""
from __future__ import annotations

import re

VCP_INPUT = 0x60
NAMES = {0x01: "VGA-1", 0x02: "VGA-2", 0x03: "DVI-1", 0x04: "DVI-2", 0x05: "Composite-1",
         0x06: "Composite-2", 0x07: "S-Video-1", 0x08: "S-Video-2", 0x09: "Tuner-1", 0x0A: "Tuner-2",
         0x0B: "Tuner-3", 0x0C: "Component-1", 0x0D: "Component-2", 0x0E: "Component-3",
         0x0F: "DP-1", 0x10: "DP-2", 0x11: "HDMI-1", 0x12: "HDMI-2"}
USUAL = (0x01, 0x03, 0x0F, 0x10, 0x11, 0x12)     # when the monitor does not list its own


def name(code: int) -> str:
    return NAMES.get(code, f"Input {code:#04x}")


def from_capabilities(caps: str) -> list[int]:
    """The inputs listed in a raw capabilities string ("...vcp(... 60(01 03 0F) ...)"); [] if none."""
    m = re.search(r"(?<![0-9A-Fa-f])60\s*\(([0-9A-Fa-f\s]*)\)", caps)
    return [int(x, 16) for x in m.group(1).split()] if m else []


def choices(listed: list[int], current: int | None) -> list[dict]:
    """[{"value": 3, "name": "DVI-1"}]: what the monitor lists, else the usual ones; the current
    one always among them."""
    codes = list(listed or USUAL)
    if current is not None and current not in codes:
        codes.append(current)
    return [{"value": c, "name": name(c)} for c in sorted(codes)]
