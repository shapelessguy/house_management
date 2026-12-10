"""The files behind a folder's icon: the .ico, .directory, desktop.ini and .hidden; which systems
use the icon; the icon library (downloaded images) and the window's remembered choices."""
from __future__ import annotations

import mimetypes
import os
import re
import struct
import urllib.parse
import urllib.request
from pathlib import Path

from PySide6.QtCore import QBuffer, QIODevice, QSettings, QSize, Qt
from PySide6.QtGui import QImage, QImageReader, QPainter

from . import HIDDEN, READONLY, SYSTEM, FolderOps

ICO_NAME = ".dir_info.ico"
ICO_SIZES = (16, 24, 32, 48, 64, 128, 256)
KDE_ICON_VALUE = "./" + ICO_NAME
WIN_ICON_LINE = f"IconResource={ICO_NAME},0"
WIN_ICON_KEYS = ("iconresource", "iconfile", "iconindex")

LINUX, BOTH, WINDOWS = "linux", "both", "windows"
TARGETS = [LINUX, BOTH, WINDOWS]            # the slider's order
TARGET_LABELS = {LINUX: "Linux only", BOTH: "Both", WINDOWS: "Windows only"}

IMAGE_FILTER = "Images (*.png *.jpg *.jpeg *.webp *.svg *.svgz *.ico *.bmp *.gif *.tif *.tiff);;All files (*)"
DOWNLOAD_MAX_BYTES = 25 * 1024 * 1024
DOWNLOAD_TIMEOUT = 30


# ---------------------------------------------------------------- writing

def write_in_place(path: Path, data: bytes) -> None:
    """Overwrite a file without recreating it: Windows refuses to recreate a hidden or system
    file (desktop.ini), and in place its attributes stay."""
    if path.exists():
        with open(path, "r+b") as f:
            f.write(data)
            f.truncate()
    else:
        with open(path, "wb") as f:
            f.write(data)


# ---------------------------------------------------------------- image -> ico

def load_image(src: Path) -> QImage:
    """Any image Qt reads (SVG drawn at 256 px); of an .ico, its largest picture."""
    reader = QImageReader(str(src))
    reader.setAutoTransform(True)
    if src.suffix.lower() in (".svg", ".svgz"):
        size = reader.size()
        reader.setScaledSize(size.scaled(256, 256, Qt.KeepAspectRatio)
                             if size.isValid() and not size.isEmpty() else QSize(256, 256))
    best = QImage()
    while True:
        img = reader.read()
        if not img.isNull() and img.width() * img.height() > best.width() * best.height():
            best = img
        if not reader.jumpToNextImage():
            break
    if best.isNull():
        raise ValueError(f"Can't read this image: {reader.errorString()}")
    return best


def make_square(img: QImage, size: int = 256) -> QImage:
    """Fit into size x size, centred, the rest transparent (not stretched)."""
    img = img.convertToFormat(QImage.Format_ARGB32)
    scaled = img.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    canvas = QImage(size, size, QImage.Format_ARGB32)
    canvas.fill(Qt.transparent)
    p = QPainter(canvas)
    p.drawImage((size - scaled.width()) // 2, (size - scaled.height()) // 2, scaled)
    p.end()
    return canvas


def _png(img: QImage) -> bytes:
    buf = QBuffer()
    buf.open(QIODevice.WriteOnly)
    img.save(buf, "PNG")
    return bytes(buf.data())


def ico_bytes(img: QImage) -> bytes:
    """An .ico with every size in ICO_SIZES, each a PNG (Windows Vista and later, KDE)."""
    pngs = []
    for s in ICO_SIZES:
        pngs.append((s, _png(img.scaled(s, s, Qt.KeepAspectRatio, Qt.SmoothTransformation))))
    out = struct.pack("<HHH", 0, 1, len(pngs))
    offset = 6 + 16 * len(pngs)
    for s, data in pngs:
        dim = 0 if s >= 256 else s                       # 0 means 256
        out += struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(data), offset)
        offset += len(data)
    return out + b"".join(d for _, d in pngs)


# ---------------------------------------------------------------- .directory (KDE)

def _lines(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8", errors="replace").splitlines() if path.exists() else []


def kde_icon(folder: Path) -> str | None:
    section = None
    for line in _lines(folder / ".directory"):
        s = line.strip()
        if s.startswith("["):
            section = s
        elif section == "[Desktop Entry]" and s.split("=", 1)[0].strip() == "Icon" and "=" in s:
            return s.split("=", 1)[1].strip()
    return None


def kde_set(folder: Path, ops: FolderOps) -> None:
    path = folder / ".directory"
    lines, out, section, done = _lines(path), [], None, False
    for line in lines:
        s = line.strip()
        if s.startswith("["):
            if section == "[Desktop Entry]" and not done:
                out.append(f"Icon={KDE_ICON_VALUE}")
                done = True
            section = s
        elif section == "[Desktop Entry]" and s.split("=", 1)[0].strip() == "Icon":
            if not done:
                out.append(f"Icon={KDE_ICON_VALUE}")
                done = True
            continue
        out.append(line)
    if not done:
        if section == "[Desktop Entry]":
            out.append(f"Icon={KDE_ICON_VALUE}")
        else:
            if out and out[-1].strip():
                out.append("")
            out += ["[Desktop Entry]", f"Icon={KDE_ICON_VALUE}"]
    write_in_place(path, ("\n".join(out) + "\n").encode("utf-8"))
    ops.set_attributes(path, add=HIDDEN)      # a dot does not hide it on Windows


def kde_remove(folder: Path) -> None:
    path = folder / ".directory"
    if not path.exists():
        return
    out, section = [], None
    for line in _lines(path):
        s = line.strip()
        if s.startswith("["):
            section = s
        elif section == "[Desktop Entry]" and s.split("=", 1)[0].strip() == "Icon":
            continue
        out.append(line)
    if any("=" in l for l in out):
        write_in_place(path, ("\n".join(out) + "\n").encode("utf-8"))
    else:
        path.unlink()


# ---------------------------------------------------------------- desktop.ini (Windows)

def find_desktop_ini(folder: Path) -> Path | None:
    for p in folder.iterdir():
        if p.name.lower() == "desktop.ini" and p.is_file():
            return p
    return None


def read_ini(path: Path) -> tuple[str, str]:
    raw = path.read_bytes()
    if raw.startswith(b"\xff\xfe"):
        return raw[2:].decode("utf-16-le", errors="replace"), "utf-16"
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw[3:].decode("utf-8", errors="replace"), "utf-8-sig"
    try:
        return raw.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        return raw.decode("cp1252", errors="replace"), "cp1252"


def write_ini(path: Path, text: str, enc: str) -> None:
    data = text.replace("\r\n", "\n").replace("\n", "\r\n")
    write_in_place(path, b"\xff\xfe" + data.encode("utf-16-le") if enc == "utf-16" else data.encode(enc))


def ini_strip_icon(text: str) -> tuple[list[str], int | None]:
    """The lines without the icon keys of [.ShellClassInfo], and where that header is."""
    out, section, header_at = [], None, None
    for line in text.replace("\r\n", "\n").split("\n"):
        s = line.strip()
        if s.startswith("["):
            section = s.lower()
            if section == "[.shellclassinfo]":
                header_at = len(out)
        elif section == "[.shellclassinfo]" and s.split("=", 1)[0].strip().lower() in WIN_ICON_KEYS:
            continue
        out.append(line)
    return out, header_at


def win_icon(folder: Path) -> str | None:
    path = find_desktop_ini(folder)
    if not path:
        return None
    section = None
    for line in read_ini(path)[0].replace("\r\n", "\n").split("\n"):
        s = line.strip()
        if s.startswith("["):
            section = s.lower()
        elif section == "[.shellclassinfo]" and "=" in s:
            key, value = (x.strip() for x in s.split("=", 1))
            if key.lower() in ("iconresource", "iconfile"):
                return value
    return None


def win_set(folder: Path, ops: FolderOps) -> None:
    path = find_desktop_ini(folder)
    if path:
        text, enc = read_ini(path)
        lines, header_at = ini_strip_icon(text)
        if header_at is None:
            lines = ["[.ShellClassInfo]", WIN_ICON_LINE] + lines
        else:
            lines.insert(header_at + 1, WIN_ICON_LINE)
        text = "\n".join(lines).rstrip("\n") + "\n"
    else:
        path, enc = folder / "desktop.ini", "utf-8"
        text = f"[.ShellClassInfo]\n{WIN_ICON_LINE}\n"
    write_ini(path, text, enc)
    ops.set_attributes(path, add=HIDDEN | SYSTEM)
    ops.set_attributes(folder, add=READONLY)      # Windows reads desktop.ini only then
    hidden_add(folder, path.name, ops)


def win_remove(folder: Path, ops: FolderOps) -> None:
    path = find_desktop_ini(folder)
    if not path:
        return
    text, enc = read_ini(path)
    lines, _ = ini_strip_icon(text)
    if [l for l in lines if l.strip() and not l.strip().startswith((";", "["))]:
        write_ini(path, "\n".join(lines).rstrip("\n") + "\n", enc)
    else:
        ops.set_attributes(path, remove=HIDDEN | SYSTEM | READONLY)
        path.unlink()
        hidden_remove(folder, path.name)
        ops.set_attributes(folder, remove=READONLY)


# ---------------------------------------------------------------- .hidden (Dolphin)

def hidden_add(folder: Path, name: str, ops: FolderOps) -> None:
    f = folder / ".hidden"
    names = _lines(f)
    if name not in names:
        names.append(name)
        write_in_place(f, ("\n".join(n for n in names if n) + "\n").encode("utf-8"))
    ops.set_attributes(f, add=HIDDEN)         # a dot does not hide it on Windows


def hidden_remove(folder: Path, name: str) -> None:
    f = folder / ".hidden"
    if not f.exists():
        return
    names = [n for n in _lines(f) if n and n != name]
    if names:
        write_in_place(f, ("\n".join(names) + "\n").encode("utf-8"))
    else:
        f.unlink()


# ---------------------------------------------------------------- which systems, and the actions

def detect_target(folder: Path) -> str | None:
    """Which systems this folder has an icon for: LINUX, BOTH, WINDOWS or None."""
    lin, win = kde_icon(folder) is not None, win_icon(folder) is not None
    return BOTH if lin and win else LINUX if lin else WINDOWS if win else None


def has_custom_icon(folder: Path) -> bool:
    return (folder / ICO_NAME).exists() or detect_target(folder) is not None


def apply_target(folder: Path, target: str, ops: FolderOps) -> None:
    """Linux and/or Windows point at .dir_info.ico; the side not wanted is taken away."""
    if target in (LINUX, BOTH):
        kde_set(folder, ops)
    else:
        kde_remove(folder)
    if target in (WINDOWS, BOTH):
        win_set(folder, ops)
    else:
        win_remove(folder, ops)
    ops.changed(folder)


def set_icon(folder: Path, src: Path, target: str, ops: FolderOps) -> None:
    ico = folder / ICO_NAME
    write_in_place(ico, ico_bytes(make_square(load_image(src))))
    ops.set_attributes(ico, add=HIDDEN)
    apply_target(folder, target, ops)


def remove_icon(folder: Path, ops: FolderOps) -> None:
    kde_remove(folder)
    win_remove(folder, ops)
    ico = folder / ICO_NAME
    if ico.exists():
        ops.set_attributes(ico, remove=HIDDEN | SYSTEM | READONLY)
        ico.unlink()
    ops.changed(folder)


# ---------------------------------------------------------------- remembered choices

def settings() -> QSettings:
    """Linux: ~/.config/CyanManager/FolderIcon.conf; Windows: the registry (HKCU)."""
    s = QSettings("CyanManager", "FolderIcon")
    if not s.contains("migrated"):        # what the first, stand-alone version remembered
        old = QSettings("folder-icon", "folder-icon")
        for key in old.allKeys():
            if not s.contains(key):
                s.setValue(key, old.value(key))
        s.setValue("migrated", True)
        s.sync()
    return s


def remember(key: str, value) -> None:
    s = settings()
    s.setValue(key, value)
    s.sync()


def default_target() -> str:
    t = settings().value("target", BOTH, type=str)
    return t if t in TARGETS else BOTH


def last_pick_dir() -> str:
    d = settings().value("last_pick_dir", "", type=str)
    return d if d and Path(d).is_dir() else str(Path.home() / "Pictures")


# ---------------------------------------------------------------- the icon library

def library_problem(path) -> str:
    """Why `path` cannot be the icon library, or "" if it can."""
    if not path:
        return "No folder for downloaded icons has been chosen yet."
    p = Path(path)
    if not p.is_dir():
        return f"The folder for downloaded icons doesn't exist anymore:\n{p}"
    if not os.access(p, os.W_OK | os.X_OK):
        return f"You can't write to the folder for downloaded icons:\n{p}"
    return ""


def get_library() -> Path | None:
    path = settings().value("library", "", type=str)
    return Path(path) if not library_problem(path) else None


def _download_name(url: str, content_type: str) -> str:
    path = urllib.parse.urlparse(url).path
    stem = re.sub(r"[^\w\- ]+", "_", Path(urllib.parse.unquote(path)).stem).strip(" ._") or "icon"
    ext = Path(path).suffix.lower()
    if not re.fullmatch(r"\.(png|jpe?g|webp|svgz?|ico|bmp|gif|tiff?)", ext):
        ext = mimetypes.guess_extension(content_type.split(";")[0].strip()) or ".img"
    return stem[:80] + ext


def download_to_library(url: str, library: Path, name: str = "") -> Path:
    """Download an image into the library; its path. Raises on failure."""
    if urllib.parse.urlparse(url).scheme not in ("http", "https"):
        raise ValueError("Only http(s) links can be downloaded.")
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (CyanManager folder icon)"})
    with urllib.request.urlopen(req, timeout=DOWNLOAD_TIMEOUT) as resp:
        ctype = resp.headers.get("Content-Type", "")
        if ctype and not ctype.startswith("image/"):
            raise ValueError(f"That link isn't an image (it's {ctype.split(';')[0]}).")
        data = resp.read(DOWNLOAD_MAX_BYTES + 1)
    if len(data) > DOWNLOAD_MAX_BYTES:
        raise ValueError("The image is larger than 25 MB.")
    guessed = _download_name(url, ctype)
    return save_to_library(data, library, name or guessed, guessed)


def save_to_library(data: bytes, library: Path, name: str, guessed: str = "") -> Path:
    """Save image bytes under a free name in the library; checks it is an image."""
    ext = Path(name).suffix.lower() or Path(guessed or name).suffix
    stem = re.sub(r"[^\w\- ]+", "_", Path(name).stem).strip(" ._")[:80] or "icon"
    dest, n = library / (stem + ext), 1
    while dest.exists():
        dest = library / f"{stem} ({n}){ext}"
        n += 1
    dest.write_bytes(data)
    try:
        load_image(dest)
    except ValueError:
        dest.unlink()
        raise
    return dest
