"""Raw pixels as a PNG, with nothing but zlib: what an OS hands over as a bitmap
(Windows' icons) becomes an image the page shows. Pure."""
from __future__ import annotations

import struct
import zlib


def _chunk(kind: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)


def encode_rgba(width: int, height: int, rgba: bytes) -> bytes:
    """rgba: width * height * 4 bytes, top row first."""
    if len(rgba) != width * height * 4:
        raise ValueError("pixel data does not match the size")
    stride = width * 4
    raw = b"".join(b"\x00" + rgba[y * stride:(y + 1) * stride] for y in range(height))
    return (b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
            + _chunk(b"IDAT", zlib.compress(raw, 9)) + _chunk(b"IEND", b""))


def bgra_to_rgba(bgra: bytes, premultiplied: bool = False) -> bytes:
    """Windows' 32-bit DIB order (blue, green, red, alpha) as RGBA."""
    out = bytearray(len(bgra))
    for i in range(0, len(bgra), 4):
        b, g, r, a = bgra[i], bgra[i + 1], bgra[i + 2], bgra[i + 3]
        if premultiplied and 0 < a < 255:
            r, g, b = (min(255, c * 255 // a) for c in (r, g, b))
        out[i], out[i + 1], out[i + 2], out[i + 3] = r, g, b, a
    return bytes(out)
