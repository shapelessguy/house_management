"""Image previews from the file manager's own thumbnail cache, so a folder is slow only the first
time anything ever showed it:

  Linux    the freedesktop cache Dolphin, Gwenview, Nautilus... share: ~/.cache/thumbnails/
           {normal,large,...}/md5(file URI).png, valid while its Thumb::MTime is the file's.
           What we have to decode ourselves is written back there, so Dolphin gets it too.
  Windows  Explorer's thumbcache, through the shell (IShellItemImageFactory.GetImage), which
           also makes the thumbnail and caches it if Explorer hasn't yet.

thumbnail(path) is called from Qt's file-info thread: it only uses QImage, never QPixmap.
"""
from __future__ import annotations

import hashlib
import os
import sys
import tempfile
import threading
from pathlib import Path

from PySide6.QtCore import QUrl, Qt
from PySide6.QtGui import QImage, QImageReader

SIZE = 96


def _decode(path: str, size: int) -> QImage:
    """Decode the image ourselves at most size x size (JPEG/SVG are decoded small directly)."""
    reader = QImageReader(path)
    reader.setAutoTransform(True)
    best = QImage()
    while True:
        full = reader.size()
        if full.isValid() and not full.isEmpty() and (full.width() > size or full.height() > size
                                                       or path.lower().endswith((".svg", ".svgz"))):
            reader.setScaledSize(full.scaled(size, size, Qt.KeepAspectRatio))
        img = reader.read()
        if not img.isNull() and img.width() * img.height() > best.width() * best.height():
            best = img
        if not reader.jumpToNextImage():       # an .ico: its largest picture
            break
    return _fit(best, size)


def _fit(img: QImage, size: int) -> QImage:
    if not img.isNull() and (img.width() > size or img.height() > size):
        img = img.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    return img


# ------------------------------------------------------------------ Linux: freedesktop cache

_FD_DIRS = (("normal", 128), ("large", 256), ("x-large", 512), ("xx-large", 1024))


def _fd_root() -> Path:
    return Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "thumbnails"


def _fd_thumbnail(path: str, size: int) -> QImage:
    uri = bytes(QUrl.fromLocalFile(path).toEncoded()).decode()
    name = hashlib.md5(uri.encode()).hexdigest() + ".png"
    try:
        mtime = str(int(os.stat(path).st_mtime))
    except OSError:
        return QImage()
    root = _fd_root()
    for folder, px in _FD_DIRS:
        if px < size:
            continue
        img = QImage(str(root / folder / name))
        if not img.isNull() and img.text("Thumb::MTime") == mtime:
            return _fit(img, size)
    # not cached (or stale): make the "normal" one, as the spec says, and keep it for everyone
    img = _decode(path, 128)
    if not img.isNull():
        _fd_save(img, root / "normal", name, uri, mtime)
    return _fit(img, size)


def _fd_save(img: QImage, folder: Path, name: str, uri: str, mtime: str) -> None:
    try:
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        img = img.convertToFormat(QImage.Format_ARGB32)
        img.setText("Thumb::URI", uri)
        img.setText("Thumb::MTime", mtime)
        img.setText("Software", "CyanManager")
        fd, tmp = tempfile.mkstemp(dir=folder, prefix=".cyan-", suffix=".png")
        os.close(fd)
        if img.save(tmp, "PNG"):
            os.chmod(tmp, 0o600)
            os.replace(tmp, folder / name)   # atomic, as the spec asks
        else:
            os.unlink(tmp)
    except OSError:
        pass                                 # read-only cache: we just don't share it


# ------------------------------------------------------------------ Windows: Explorer's cache

_com = threading.local()


def _win_thumbnail(path: str, size: int) -> QImage:
    import ctypes
    from ctypes import wintypes

    ole32, shell32, gdi32 = ctypes.windll.ole32, ctypes.windll.shell32, ctypes.windll.gdi32
    if not getattr(_com, "ready", False):    # COM, once per thread (Qt's file-info thread)
        ole32.CoInitializeEx(None, 0x2)      # COINIT_APARTMENTTHREADED
        _com.ready = True

    class GUID(ctypes.Structure):
        _fields_ = [("a", wintypes.DWORD), ("b", wintypes.WORD), ("c", wintypes.WORD),
                    ("d", ctypes.c_ubyte * 8)]

    class SIZE(ctypes.Structure):
        _fields_ = [("cx", wintypes.LONG), ("cy", wintypes.LONG)]

    iid = GUID(0xBCC18B79, 0xBA16, 0x442F, (ctypes.c_ubyte * 8)(0x80, 0xC4, 0x8A, 0x59, 0xC3, 0x0C, 0x46, 0x3B))
    factory = ctypes.c_void_p()
    shell32.SHCreateItemFromParsingName.argtypes = [wintypes.LPCWSTR, ctypes.c_void_p,
                                                    ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p)]
    if shell32.SHCreateItemFromParsingName(path, None, ctypes.byref(iid), ctypes.byref(factory)) != 0:
        return QImage()
    vtbl = ctypes.cast(factory, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    release = ctypes.WINFUNCTYPE(wintypes.ULONG, ctypes.c_void_p)(vtbl[2])
    get_image = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, SIZE, ctypes.c_int,
                                   ctypes.POINTER(wintypes.HBITMAP))(vtbl[3])
    hbitmap = wintypes.HBITMAP()
    try:
        # SIIGBF_THUMBNAILONLY: the image itself, never the file type's icon
        if get_image(factory, SIZE(size, size), 0x8, ctypes.byref(hbitmap)) != 0 or not hbitmap:
            return QImage()
        return _fit(QImage.fromHBITMAP(int(hbitmap.value)), size)
    finally:
        if hbitmap:
            gdi32.DeleteObject(hbitmap)
        release(factory)


# ------------------------------------------------------------------ the one entry point

def thumbnail(path: str, size: int = SIZE) -> QImage:
    """A preview of the image, at most size x size, in proportion; null if it can't be read."""
    try:
        img = _win_thumbnail(path, size) if sys.platform == "win32" else _fd_thumbnail(path, size)
    except Exception:
        img = QImage()
    return img if not img.isNull() else _decode(path, size)
