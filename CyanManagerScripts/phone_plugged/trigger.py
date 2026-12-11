"""CyanManager trigger: the Galaxy S25 plugged in by USB (Linux).

check() is true once each time the phone is plugged in with its files reachable (USB
mode "File transfer": it offers an MTP interface; charging only does not). A flag,
`armed`, says whether it may fire: seeing the phone unplugged, or without file transfer,
arms it; firing disarms it. So it is not true again while the phone stays plugged in,
only after it has been seen gone; and not if it was already there when the trigger
started. Plugged in to charge, then switched to File transfer: that fires.

Samsung phones are USB vendor 04e8. SERIAL narrows it to one phone (the S25): its
serial number, as `adb shell getprop ro.serialno` or `phone_plugged/trigger.py` says
while it is plugged in. Empty: any Samsung phone.

    python trigger.py        lists the Samsung phones plugged in now (to find SERIAL)
"""
from __future__ import annotations

from pathlib import Path

SAMSUNG = "04e8"
SERIAL = "RFCY21D9PCK"   # the S25 (SM-S931U1); empty: any Samsung phone

USB = Path("/sys/bus/usb/devices")


def _read(d: Path, name: str) -> str:
    try:
        return (d / name).read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""


def has_mtp(d: Path) -> bool:
    """Does the USB device offer MTP (its files)? An interface of class 06/01/01 (still image,
    which MTP is), or one named MTP."""
    for i in d.glob(f"{d.name}:*"):
        if (_read(i, "bInterfaceClass"), _read(i, "bInterfaceSubClass"), _read(i, "bInterfaceProtocol")) == ("06", "01", "01") \
                or _read(i, "interface").upper() == "MTP":
            return True
    return False


def find_phones() -> list[dict]:
    """The Samsung phones on the USB bus now: {port, vendor, product_id, manufacturer, product, serial,
    speed, files} (files: in File transfer mode)."""
    out = []
    for d in sorted(USB.glob("*")):
        if _read(d, "idVendor").lower() != SAMSUNG:
            continue
        serial = _read(d, "serial")
        if SERIAL and serial != SERIAL:
            continue
        out.append({"port": d.name, "vendor": SAMSUNG, "product_id": _read(d, "idProduct"),
                    "manufacturer": _read(d, "manufacturer"), "product": _read(d, "product"),
                    "serial": serial, "speed": _read(d, "speed"), "files": has_mtp(d)})
    return out


armed: bool | None = None     # may it fire? None: not looked yet


def check() -> bool:
    global armed
    present = any(p["files"] for p in find_phones())
    if armed is None:             # first look: a phone plugged in already does not count
        armed = not present
        return False
    if not present:
        if not armed:
            print("unplugged: armed")
        armed = True
        return False
    if armed:
        armed = False
        print("plugged in: firing")
        return True
    return False


if __name__ == "__main__":
    phones = find_phones()
    for p in phones:
        print(f"{p['port']:<10} {p['vendor']}:{p['product_id']}  {p['manufacturer']} {p['product']}  serial={p['serial']}"
              f"  {'file transfer' if p['files'] else 'no file transfer (charging only?)'}")
    if not phones:
        print("no Samsung phone plugged in" + (f" with serial {SERIAL}" if SERIAL else ""))
