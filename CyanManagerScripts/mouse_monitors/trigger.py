"""CyanManager trigger: the desk's USB hub plugged in or pulled out (Linux).

The hub (Bridgesil USB 3.2, 35d6:2510 on the USB 2 side, 35d6:3510 on the USB 3 side)
carries the mouse's receiver, the webcam and the rest of the desk. check() is true once
each time the hub comes or goes, so CyanManager's "Desk USB hub for monitors" function runs; apply.py
next to it then looks for the hub itself and applies the monitor profile that goes with
it: there, Normal; gone, Work. Not on the first look: whatever the state is when the
trigger starts, nothing runs.

    python trigger.py        says whether the hub is plugged in now
"""
from __future__ import annotations

from pathlib import Path

BRIDGESIL = "35d6"
HUB = {"2510", "3510"}     # its USB 2 and USB 3 sides: either one seen means it is plugged in

USB = Path("/sys/bus/usb/devices")


def _read(d: Path, name: str) -> str:
    try:
        return (d / name).read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""


def plugged() -> bool:
    return any(_read(d, "idVendor").lower() == BRIDGESIL and _read(d, "idProduct").lower() in HUB
               for d in USB.glob("*"))


last: bool | None = None      # the hub at the last look; None: not looked yet


def check() -> bool:
    global last
    now = plugged()
    if last is None or now == last:
        last = now
        return False
    last = now
    print("hub plugged in: Normal" if now else "hub pulled out: Work")
    return True


if __name__ == "__main__":
    print("hub plugged in" if plugged() else "hub not plugged in")
