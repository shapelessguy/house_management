"""A program's icon on Windows, as the old CyanManager drew it (gui/app_icons.py), without Qt:
the icon inside its program file, else its Start menu entry's (a store app's, which follows
its updates), turned into a PNG here (common/png.py).
"""
from __future__ import annotations

import ctypes
import ntpath
import threading
from ctypes import wintypes as W

from ..common.png import bgra_to_rgba, encode_rgba
from . import win32

_IID_IShellItemImageFactory = "bcc18b79-ba16-442f-80c4-8a59c30c463b"


def _bits(hbm) -> tuple[int, int, bytes] | None:
    """A bitmap's pixels as 32-bit BGRA, top row first."""
    bm = win32.BITMAP()
    if not win32.GetObjectW(hbm, ctypes.sizeof(bm), ctypes.byref(bm)):
        return None
    w, h = bm.bmWidth, abs(bm.bmHeight)
    hdr = win32.BITMAPINFOHEADER(biSize=ctypes.sizeof(win32.BITMAPINFOHEADER), biWidth=w, biHeight=-h,
                                 biPlanes=1, biBitCount=32)
    buf = ctypes.create_string_buffer(w * h * 4)
    dc = win32.GetDC(None)
    try:
        if not win32.GetDIBits(dc, hbm, 0, h, buf, ctypes.byref(hdr), win32.DIB_RGB_COLORS):
            return None
    finally:
        win32.ReleaseDC(None, dc)
    return w, h, buf.raw


def _icon_png(hicon) -> bytes | None:
    info = win32.ICONINFO()
    if not win32.GetIconInfo(hicon, ctypes.byref(info)):
        return None
    try:
        color = _bits(info.hbmColor) if info.hbmColor else None
        if color is None:
            return None
        w, h, bgra = color
        if not any(bgra[i] for i in range(3, len(bgra), 4)):
            # an icon without alpha: its mask says what is transparent (white in the mask)
            mask = _bits(info.hbmMask)
            px = bytearray(bgra)
            for i in range(3, len(px), 4):
                px[i] = 0 if mask and mask[2][i - 1] else 255
            bgra = bytes(px)
        return encode_rgba(w, h, bgra_to_rgba(bgra))
    finally:
        for hbm in (info.hbmColor, info.hbmMask):
            if hbm:
                win32.DeleteObject(hbm)


def icon_from_exe(path: str) -> bytes | None:
    if not path or not ntpath.isabs(path):
        return None
    if ntpath.basename(path).lower() == "chrome_proxy.exe":     # no icon of its own
        path = ntpath.join(ntpath.dirname(path), "chrome.exe")
    large, small = W.HICON(), W.HICON()
    if not win32.ExtractIconExW(path, 0, ctypes.byref(large), ctypes.byref(small), 1):
        return None
    try:
        h = large.value or small.value
        return _icon_png(h) if h else None
    finally:
        for h in (large.value, small.value):
            if h:
                win32.DestroyIcon(h)


def icon_from_app_id(app_id: str, size: int) -> bytes | None:
    """The icon the Start menu shows for an AppID."""
    win32.com_init()
    factory = ctypes.c_void_p()
    hr = win32.SHCreateItemFromParsingName("shell:AppsFolder\\" + app_id, None,
                                           ctypes.byref(win32.GUID.of(_IID_IShellItemImageFactory)), ctypes.byref(factory))
    if hr != 0 or not factory.value:
        return None
    try:
        hbm = W.HBITMAP()
        get_image = win32.com_method(factory.value, 3, win32.HRESULT, win32.SIZE, ctypes.c_int,
                                     ctypes.POINTER(W.HBITMAP))
        if get_image(win32.SIZE(size, size), win32.SIIGBF_ICONONLY, ctypes.byref(hbm)) != 0 or not hbm.value:
            return None
        try:
            bits = _bits(hbm)
            return encode_rgba(bits[0], bits[1], bgra_to_rgba(bits[2], premultiplied=True)) if bits else None
        finally:
            win32.DeleteObject(hbm)
    finally:
        win32.com_release(factory.value)


class WindowsIcons:
    def __init__(self):
        self._lock = threading.Lock()

    def icon(self, app_id: str = "", exe: str = "", size: int = 48) -> tuple[bytes, str] | None:
        with self._lock:
            png = None
            # its AppUserModelID first: a web app's own icon, not its browser's
            if app_id and not app_id.lower().endswith(".exe"):
                png = icon_from_app_id(app_id, size)
            if png is None and exe:
                png = icon_from_exe(exe)
            return (png, "image/png") if png else None
