"""A picture made its folder's icon, from the viewer's "Use as folder icon".

The same three files the folder-icon tool (codebase/folder-icon) writes, so
Dolphin, Windows and the gallery (movie_prep.folder_icon) all show it:

  .dir_info.ico  the icon: the middle square of the picture, at 16 to
                 256 pixels (PNG images in an ICO, read by Windows since
                 Vista, by KDE and by ffmpeg) -- cropped rather than fitted
                 in with see-through bands, so it fills a card edge to edge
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


def _png(src: Path | bytes, size: int, at: tuple[float, float] | None = None) -> bytes:
    """A `size` square of the picture (a file, or a PNG in memory), what is
    see-through in it kept: its middle one, or with `at` the square as
    wide as its short side whose place along the long side is at[0]
    across (0 the left edge, 1 the right) and at[1] down. ffmpeg turns
    a photo upright by its EXIF first, as the browser shows it."""
    if at is None:
        vf = (f"scale={size}:{size}:force_original_aspect_ratio=increase:flags=lanczos,format=rgba,"
              f"crop={size}:{size}")
    else:
        fx, fy = (min(1.0, max(0.0, float(v))) for v in at)
        side = "min(iw,ih)"
        vf = (f"crop=w='{side}':h='{side}':x='(iw-{side})*{fx:.4f}':y='(ih-{side})*{fy:.4f}',"
              f"scale={size}:{size}:flags=lanczos,format=rgba")
    piped = isinstance(src, bytes)
    # In memory: a PNG (the 256 one, made here) or a JPEG (a video's frame
    # as the viewer showed it).
    fmt = "png_pipe" if piped and src[:8] == b"\x89PNG\r\n\x1a\n" else "jpeg_pipe"
    r = subprocess.run([FFMPEG, *([] if piped else ["-nostdin"]), "-v", "error",
                        *(["-f", fmt, "-i", "pipe:0"] if piped else ["-i", str(src)]),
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


def set_icon(area_name: str, rel: str, folder_rel: str | None = None,
             at: tuple[float, float] | None = None, frame: bytes | None = None) -> dict:
    """Make `rel` the icon of the folder `folder_rel` (by default, the one
    `rel` is in). `rel` is a picture -- its middle square, or the one at
    `at` (see _png) -- a video -- the frame its owner picked as its
    thumbnail, or its first, or `frame` (a JPEG of the one the viewer
    showed) -- or a folder with an icon of its own (movie_prep.folder_icon),
    whose icon is then taken as it is. The caller has checked that the
    user may see `rel` and manages the folder."""
    src = movie_prep.resolve_entry(area_name, rel)
    root = Path(movie_prep.area(area_name)[0]).resolve()
    folder = movie_prep.resolve_entry(area_name, folder_rel) if folder_rel is not None else src.parent
    if not folder.is_dir():
        raise PrepError("not a folder", 400)
    if folder == root:
        raise PrepError("the top has no icon of its own", 400)
    if src == folder:
        raise PrepError("a folder cannot be its own icon", 400)

    kind = None if src.is_dir() else movie_prep.file_kind(src)
    picture: Path | bytes = src
    if frame is not None and kind != "video":
        raise PrepError("a frame comes from a video", 400)
    if src.is_dir():
        icon = movie_prep.folder_icon(src)
        if not icon:
            raise PrepError("that folder has no icon of its own", 400)
        # An .ico as it is, all its sizes; another picture made into one.
        data = icon.read_bytes() if icon.suffix.lower() == ".ico" else None
        picture = icon
    elif kind == "video":
        data = None
        if frame is not None:
            picture = frame
        else:
            # The frame its owner picked (as thumbs.thumbnail shows it), or
            # ffmpeg's first one.
            from api.services import folder_access
            pid = folder_access.video_poster(area_name, rel) if folder_access.shared(area_name) else None
            if pid and folder_access.poster_path(pid).is_file():
                picture = folder_access.poster_path(pid)
    elif kind != "image":
        raise PrepError("only a picture or a video can be a folder's icon", 400)
    else:
        data = None
    if data is None:
        big = _png(picture, 256, at)
        # The smaller sizes from the 256 one: quick, rather than seven
        # reads of a 20-megapixel photo.
        data = _ico([(s, _png(big, s)) for s in SIZES if s != 256] + [(256, big)])
    ico = folder / ICO_NAME
    tmp = folder / _TMP(ICO_NAME)
    tmp.write_bytes(data)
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
    return {"folder": str(folder.relative_to(root)), "icon": int(ico.stat().st_mtime)}
