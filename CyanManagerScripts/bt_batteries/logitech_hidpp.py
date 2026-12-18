"""The charge of the mouse behind the Logitech Lightspeed receiver (Windows): the G502 X PLUS.

The mouse talks to its receiver, not to Windows' Bluetooth, so Windows never shows its
charge. It is asked over HID++ 2.0, through the receiver code g502_scroll.py already has
(find_receiver, Receiver.call):
    0x0000 ROOT            the index of each feature below
    0x1004 UNIFIED_BATTERY get_status (fn 1): [0] percent  [2] charging state
    0x1000 BATTERY_STATUS  fn 0: [0] percent (older mice, when 0x1004 is missing)
    0x0005 DEVICE_NAME     fn 0: length; fn 1 <offset>: up to 16 characters
It is published as "Logitech <name>", the name Linux (UPower) gives it, so both PCs update the
same row in CyanHouse.

A mouse that is off or asleep does not answer: then it is not in the list.

    python logitech_hidpp.py     prints {name: percent}
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "g502_scroll"))
from g502_scroll import HidppError, Receiver, find_receiver  # noqa: E402

F_UNIFIED_BATTERY, F_BATTERY_STATUS, F_DEVICE_NAME = 0x1004, 0x1000, 0x0005
SLOTS = range(1, 7)          # the receiver's device slots
PROBE = 0.25                 # seconds a slot gets to answer the first question

# The mouse sleeps a few seconds after it stops moving, and then does not answer. While the
# receiver is plugged in, its last reading stands for up to KEEP seconds, so it does not show
# as disconnected every time it dozes off.
CACHE = Path.home() / ".cache" / "cyanmanager" / "logitech_batteries.json"
KEEP = 30 * 60


def _index(rx: Receiver, dev: int, feature: int) -> int | None:
    """The feature's index on the device; 0 when it lacks it, None when the device is silent."""
    try:
        r = rx.call(dev, 0x00, 0, feature >> 8, feature & 0xFF, timeout=PROBE)
    except HidppError:
        return 0
    return None if r is None else r[0]


def _name(rx: Receiver, dev: int) -> str:
    idx = _index(rx, dev, F_DEVICE_NAME)
    if not idx:
        return ""
    r = rx.call(dev, idx, 0)
    if not r:
        return ""
    length, name = r[0], b""
    while len(name) < length:
        part = rx.call(dev, idx, 1, len(name))
        if not part:
            break
        name += part[:length - len(name)]
    return name.decode("utf-8", "replace").strip("\0 ")


def _percent(rx: Receiver, dev: int) -> int | None:
    idx = _index(rx, dev, F_UNIFIED_BATTERY)
    if idx:
        r = rx.call(dev, idx, 1)
        # [1] is the level: exactly one of critical/low/good/full. Anything else is not a
        # status reply (a first test once read 15 = 0x0F, the "levels supported" mask)
        if r and 0 <= r[0] <= 100 and r[1] in (0x01, 0x02, 0x04, 0x08):
            return r[0]
        return None
    idx = _index(rx, dev, F_BATTERY_STATUS)
    if idx:
        r = rx.call(dev, idx, 0)
        if r and 0 < r[0] <= 100:
            return r[0]
    return None


def connected_devices() -> dict[str, int]:
    """{"Logitech <name>": percent} for each device on the receiver: read now when it answers,
    else its last reading if that is under KEEP seconds old. {} without the receiver."""
    path = find_receiver()
    if not path:
        return {}
    now = _read_now(path)
    try:
        cache = json.loads(CACHE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cache = {}
    t = time.time()
    for name, pct in now.items():
        cache[name] = {"charge": pct, "at": t}
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    CACHE.write_text(json.dumps(cache), encoding="utf-8")
    return {name: c["charge"] for name, c in cache.items() if t - c["at"] < KEEP}


def _read_now(path: str) -> dict[str, int]:
    found: dict[str, int] = {}
    with Receiver(path) as rx:
        for dev in SLOTS:
            try:
                unified = _index(rx, dev, F_UNIFIED_BATTERY)
                if unified is None:
                    continue            # silent: an empty slot, or the mouse is off
                if not unified and not _index(rx, dev, F_BATTERY_STATUS):
                    continue            # no battery feature
                pct = _percent(rx, dev)
                if pct is None:
                    continue
                name = _name(rx, dev) or f"device {dev}"
                found[name if name.lower().startswith("logitech") else f"Logitech {name}"] = pct
            except (HidppError, OSError, TypeError):
                continue
    return found


if __name__ == "__main__":
    t = time.monotonic()
    print(json.dumps(connected_devices()), f"in {time.monotonic() - t:.2f} s")
