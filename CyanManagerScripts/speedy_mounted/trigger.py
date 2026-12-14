"""CyanManager trigger: SPEEDY (the Samsung 850 EVO, btrfs) mounted at /mnt/SPEEDY (Linux).

check() is true once each time SPEEDY gets mounted. Like phone_plugged/trigger.py, a flag
`armed` says whether it may fire: seeing it not mounted arms it, firing disarms it. So it
does not fire while it stays mounted, nor when it was already mounted when the trigger
started.

    python trigger.py        says whether SPEEDY is mounted now, and from which device
"""
from __future__ import annotations

import os
from pathlib import Path

MOUNT_POINT = "/mnt/SPEEDY"
UUID = "9afc20dd-4f3a-4945-b327-736c3db38541"     # /etc/fstab's SPEEDY


def _unescape(s: str) -> str:
    """/proc/self/mountinfo writes spaces and the like as octal: \\040."""
    return s.encode().decode("unicode_escape") if "\\" in s else s


def mounted() -> dict | None:
    """SPEEDY's mount now: {device, mount_point, fstype}, or None if it is not mounted
    (or something else is mounted there)."""
    try:
        dev = os.path.realpath(f"/dev/disk/by-uuid/{UUID}")
    except OSError:
        return None
    if not Path(dev).exists():           # the SSD is not plugged in
        return None
    try:
        lines = Path("/proc/self/mountinfo").read_text().splitlines()
    except OSError:
        return None
    for line in lines:
        left, _, right = line.partition(" - ")
        f, r = left.split(), right.split()
        if len(f) < 5 or len(r) < 2 or _unescape(f[4]) != MOUNT_POINT:
            continue
        if os.path.realpath(_unescape(r[1])) == dev:
            return {"device": dev, "mount_point": MOUNT_POINT, "fstype": r[0]}
    return None


armed: bool | None = None     # may it fire? None: not looked yet


def check() -> bool:
    global armed
    present = mounted() is not None
    if armed is None:             # first look: already mounted does not count
        armed = not present
        return False
    if not present:
        if not armed:
            print("unmounted: armed")
        armed = True
        return False
    if armed:
        armed = False
        print("mounted: firing")
        return True
    return False


if __name__ == "__main__":
    m = mounted()
    print(f"SPEEDY mounted: {m['device']} on {m['mount_point']} ({m['fstype']})" if m else "SPEEDY is not mounted")
