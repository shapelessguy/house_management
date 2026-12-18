"""The charge of the AULA F99 Pro keyboard behind its 2.4G dongle (Linux): "CX 2.4G Wireless
Receiver", USB 3554:fa09.

It is asked on the dongle's vendor interface (interface 1, usage page 0xFF02), report 0x13,
20 bytes with the sum of the first 19 (& 0xFF) as the last:
    -> 13 05 01 00 00 .. 00 19                  "get info" (as in OpenRGB issue #5166)
    <- 13 05 01 00 0a 03 00 00 00 01 58 01 .. <sum>    the info (0x58: the model)
    <- 13 0a 01 00 04 05 <percent> <state> 00 .. <sum>  the charge, sent right after it
    <state>  bit 0x10: on the cable
The keyboard sends that charge report by itself too, when the cable is plugged in or out.

A keyboard that does not answer (off, or asleep) keeps its last reading for up to KEEP
seconds, so it does not show as disconnected every time it dozes off.

Reading the dongle needs /etc/udev/rules.d/70-aula-f99.rules (uaccess on that interface).

    python aula_f99.py           prints {name: percent}
"""
from __future__ import annotations

import json
import os
import select
import time
from pathlib import Path

NAME = "AULA F99 Pro"
VID_PID = "00003554:0000FA09"   # as the hidraw device's uevent writes it (HID_ID=0003:...)
INTERFACE = "1.1"               # the vendor interface: ".../1-1.4.1:1.1/0003:3554:FA09.0003"
QUERY = bytes([0x13, 0x05, 0x01] + [0] * 16 + [0x19])
HEADER = bytes.fromhex("130a01000405")
ANSWER = 1.5                    # seconds the keyboard gets to answer

CACHE = Path.home() / ".cache" / "cyanmanager" / "aula_f99.json"
KEEP = 30 * 60


def find_dongle() -> Path | None:
    """The dongle's vendor hidraw node (/dev/hidrawN), None when it is not plugged in."""
    for h in sorted(Path("/sys/class/hidraw").glob("hidraw*")):
        try:
            uevent = (h / "device" / "uevent").read_text()
        except OSError:
            continue
        if VID_PID in uevent.upper() and f":{INTERFACE}/" in str((h / "device").resolve()):
            return Path("/dev") / h.name
    return None


def parse(report: bytes) -> tuple[int, bool] | None:
    """(percent, on the cable) from a charge report, None for any other report."""
    if len(report) < 20 or not report.startswith(HEADER):
        return None
    if sum(report[:19]) & 0xFF != report[19] or report[6] > 100:
        return None
    return report[6], bool(report[7] & 0x10)


def ask(dev: Path) -> tuple[int, bool] | None:
    """Sends QUERY and waits up to ANSWER seconds for the charge report."""
    fd = os.open(dev, os.O_RDWR | os.O_NONBLOCK)
    try:
        os.write(fd, QUERY)
        end = time.monotonic() + ANSWER
        while (left := end - time.monotonic()) > 0:
            if select.select([fd], [], [], left)[0]:
                got = parse(os.read(fd, 64))
                if got:
                    return got
        return None
    finally:
        os.close(fd)


def connected_devices() -> dict[str, int]:
    """{NAME: percent} while the dongle is plugged in and the keyboard answers (or answered
    within KEEP seconds)."""
    dev = find_dongle()
    if dev is None:
        return {}
    got = ask(dev)
    if got:
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        CACHE.write_text(json.dumps({"percent": got[0], "charging": got[1], "at": time.time()}))
        return {NAME: got[0]}
    try:
        last = json.loads(CACHE.read_text())
        if time.time() - last["at"] <= KEEP:
            return {NAME: int(last["percent"])}
    except (OSError, ValueError, KeyError):
        pass
    return {}


if __name__ == "__main__":
    print(json.dumps(connected_devices()))
