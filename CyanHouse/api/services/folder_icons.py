"""A picture made its folder's icon, from the viewer's "Use as folder icon".

The same three files the folder-icon tool (codebase/folder-icon) writes, so
Dolphin, Windows and the gallery (movie_prep.folder_icon) all show it:

  .dir_info.ico  the icon: the picture centred on a transparent square,
                 at 16 to 256 pixels (PNG images in an ICO, read by
                 Windows since Vista, by KDE and by ffmpeg)
  .directory     KDE:     [Desktop Entry] Icon=./.dir_info.ico
  desktop.ini    Windows: [.ShellClassInfo] IconResource=.dir_info.ico,0
                 (and named in .hidden, so Dolphin does not show it)

Whatever else the two settings files hold (Dolphin's view, Windows'
folder type) is kept. ffmpeg does the scaling: the server has no Pillow.
"""
import os
import struct
import subprocess
from pathlib import Path

from api.config import FFMPEG
from api.services import movie_prep
from api.services.movie_prep import PrepError

ICO_NAME = ".dir_info.ico"
SIZES = (16, 24, 32, 48, 64, 128, 256)
KDE_SECTION, KDE_LINE = "[Desktop Entry]", "Icon=./" + ICO_NAME
WIN_SECTION, WIN_LINE = "[.ShellClassInfo]", f"IconResource={ICO_NAME},0"
WIN_KEYS = ("iconresource", "iconfile", "iconindex")
# A file being written: a name the listings and the file watcher already
# leave out (movie_prep.SERVER_TEMP), until it is renamed into place.
_TMP = lambda name: f".{name}.cyanpart-icon"


def _png(src: Path | bytes, size: int) -> bytes:
    """The picture (a file, or a PNG in memory) fitted into a `size`
    square, centred, transparent around."""
    vf = (f"scale={size}:{size}:force_original_aspect_ratio=decrease:flags=lanczos,format=rgba,"
          f"pad={size}:{size}:(ow-iw)/2:(oh-ih)/2:color=black@0")
    piped = isinstance(src, bytes)
    r = subprocess.run([FFMPEG, *([] if piped else ["-nostdin"]), "-v", "error",
                        *(["-f", "png_pipe", "-i", "pipe:0"] if piped else ["-i", str(src)]),
                        "-frames:v", "1", "-vf", vf, "-f", "image2pipe", "-c:v", "png", "pipe:1"],
                       input=src if piped else None, capture_output=True, timeout=60)
    if r.returncode or not r.stdout:
        raise PrepError(f"could not read the picture: {r.stderr.decode(errors='replace').strip()[:200]}", 400)
    return r.stdout


def _ico(images: list[tuple[int, bytes]]) -> bytes:
    """An ICO file holding these PNGs (size, data): a 6-byte header, a
    16-byte entry per image, then the images. 256 is written as 0."""
    head = struct.pack("<HHH", 0, 1, len(images))
    entries, data = b"", b""
    offset = 6 + 16 * len(images)
    for size, png in images:
        entries += struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(png), offset + len(data))
        data += png
    return head + entries + data


def _read(path: Path) -> tuple[str, str]:
    """A settings file's text and its encoding (Windows may write UTF-16)."""
    raw = path.read_bytes()
    if raw.startswith(b"\xff\xfe"):
        return raw[2:].decode("utf-16-le", errors="replace"), "utf-16"
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw[3:].decode("utf-8", errors="replace"), "utf-8-sig"
    try:
        return raw.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        return raw.decode("cp1252", errors="replace"), "cp1252"


def _write(path: Path, text: str, enc: str, crlf: bool) -> None:
    text = text.replace("\r\n", "\n")
    if crlf:
        text = text.replace("\n", "\r\n")
    raw = b"\xff\xfe" + text.encode("utf-16-le") if enc == "utf-16" else text.encode(enc)
    tmp = path.with_name(_TMP(path.name))
    tmp.write_bytes(raw)
    os.replace(tmp, path)


def _with_line(text: str, section: str, line: str, drop: tuple[str, ...]) -> str:
    """`text` with `line` first in `section` (made at the top if missing),
    and the section's keys in `drop` taken out; everything else as it was."""
    out, current, header_at = [], None, None
    for raw in text.replace("\r\n", "\n").split("\n"):
        s = raw.strip()
        if s.startswith("["):
            current = s.lower()
            if current == section.lower() and header_at is None:
                header_at = len(out)
        elif current == section.lower() and s.split("=", 1)[0].strip().lower() in drop:
            continue
        out.append(raw)
    if header_at is None:
        out = [section, line] + ([""] if any(x.strip() for x in out) else []) + out
    else:
        out.insert(header_at + 1, line)
    return "\n".join(out).rstrip("\n") + "\n"


def _find(folder: Path, name: str) -> Path:
    """`name` in `folder`, whatever its case (Windows writes Desktop.ini)."""
    for p in folder.iterdir():
        if p.name.lower() == name.lower() and p.is_file():
            return p
    return folder / name


def set_from_picture(area_name: str, rel: str) -> dict:
    """Make the picture at `rel` its folder's icon. The caller has checked
    that the user manages that folder."""
    src = movie_prep.resolve_in_area(area_name, rel)
    if movie_prep.file_kind(src) != "image":
        raise PrepError("only a picture can be a folder's icon", 400)
    folder = src.parent
    root, _ = movie_prep.area(area_name)
    if folder == Path(root).resolve():
        raise PrepError("a picture at the top has no folder of its own", 400)

    big = _png(src, 256)
    # The smaller sizes from the 256 one: quick, rather than seven reads of
    # a 20-megapixel photo.
    images = [(s, _png(big, s)) for s in SIZES if s != 256] + [(256, big)]
    ico = folder / ICO_NAME
    tmp = folder / _TMP(ICO_NAME)
    tmp.write_bytes(_ico(images))
    os.replace(tmp, ico)

    kde = folder / ".directory"
    text, enc = _read(kde) if kde.is_file() else ("", "utf-8")
    _write(kde, _with_line(text, KDE_SECTION, KDE_LINE, ("icon",)), enc, crlf=False)

    win = _find(folder, "desktop.ini")
    text, enc = _read(win) if win.is_file() else ("", "utf-8")
    _write(win, _with_line(text, WIN_SECTION, WIN_LINE, WIN_KEYS), enc, crlf=True)

    hidden = folder / ".hidden"
    names = hidden.read_text(errors="replace").splitlines() if hidden.is_file() else []
    if win.name not in names:
        hidden.write_text("\n".join([n for n in names if n.strip()] + [win.name]) + "\n")

    movie_prep._bump(folder)
    return {"folder": str(folder.relative_to(Path(root).resolve())), "icon": int(ico.stat().st_mtime)}
