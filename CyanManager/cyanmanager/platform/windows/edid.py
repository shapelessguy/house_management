"""A monitor's EDID: who made it, its model and serial, as KDE reads them, so a screen has
the same id on both OSes (common.displays.display_id). Pure.

The maker is a three-letter PNP code, named through the same list KWin uses (pnp.ids,
from hwdata); the model is the monitor's name descriptor, else its product code; the serial
its serial descriptor, else the serial number field.
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

_PNP_FILE = Path(__file__).with_name("pnp.ids")


@lru_cache(maxsize=1)
def vendors() -> dict[str, str]:
    out = {}
    try:
        for line in _PNP_FILE.read_text(encoding="utf-8", errors="replace").splitlines():
            code, _, name = line.partition("\t")
            if len(code) == 3 and name:
                out[code] = name.strip()
    except OSError:
        pass
    return out


@dataclass(frozen=True)
class Edid:
    pnp: str            # "HKC"
    manufacturer: str   # "HKC OVERSEAS LIMITED" (the code itself if unknown)
    model: str          # "24N1A"
    serial: str         # "0000000000001"


def _text(block: bytes) -> str:
    return block.split(b"\x0a", 1)[0].decode("cp437", errors="replace").strip()


def parse(data: bytes) -> Edid | None:
    if len(data) < 128 or data[:8] != b"\x00\xff\xff\xff\xff\xff\xff\x00":
        return None
    v = int.from_bytes(data[8:10], "big")
    pnp = "".join(chr(((v >> s) & 0x1F) + 64) for s in (10, 5, 0))
    product = int.from_bytes(data[10:12], "little")
    number = int.from_bytes(data[12:16], "little")
    name = serial = ""
    for off in (54, 72, 90, 108):
        d = data[off:off + 18]
        if d[:3] == b"\x00\x00\x00":
            if d[3] == 0xFC and not name:
                name = _text(d[5:])
            elif d[3] == 0xFF and not serial:
                serial = _text(d[5:])
    return Edid(pnp=pnp, manufacturer=vendors().get(pnp, pnp), model=name or f"{product:04X}",
                serial=serial or (str(number) if number else ""))
