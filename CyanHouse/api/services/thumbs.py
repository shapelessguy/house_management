"""Small copies of pictures, for the Images tab's gallery.

A gallery of full-size photos would pull megabytes per tile; each picture is
instead scaled once to a few widths (ffmpeg, which the server already has
for films) and kept on disk. A copy is keyed by the picture's path, size and
time, so an edited or replaced picture gets a fresh one, and a GIF shows its
first frame.
"""
import hashlib
import subprocess
import threading
from pathlib import Path

from api.config import API_DATA_DIR, FFMPEG
from api.services import movie_prep
from api.services.movie_prep import PrepError

THUMB_DIR = API_DATA_DIR / "thumbs"
# The widths asked for are rounded up to one of these, so a size slider
# does not make a new copy for every pixel.
WIDTHS = (240, 400, 640, 960)
_locks: dict[str, threading.Lock] = {}
_locks_lock = threading.Lock()
# How many ffmpeg runs make thumbnails at once. A first scroll through
# thousands of photos asks for them all together; the rest wait their turn
# rather than starting dozens of ffmpegs and taking every CPU.
_working = threading.BoundedSemaphore(3)


def thumbnail(area_name: str, rel: str, width: int) -> Path:
    """A JPEG of a picture in a browsable folder, at least `width` pixels
    wide (or as it is, when it is smaller). A video's is its first frame;
    a folder's is its own icon, when it has one (a PNG)."""
    entry = movie_prep.resolve_entry(area_name, rel)
    if entry.is_dir():
        # A folder's own icon (movie_prep.folder_icon), as a PNG: icons
        # are see-through around their shape, which a JPEG would fill black.
        icon = movie_prep.folder_icon(entry)
        if not icon:
            raise PrepError("no icon", 404)
        return scaled(icon, width, png=True)
    path = movie_prep.resolve_in_area(area_name, rel)
    kind = movie_prep.file_kind(path)
    if kind not in ("image", "video") or not path.is_file():
        raise PrepError("not a picture", 400)
    if kind == "video":
        # The frame its owner picked for it (folder_access.video_poster).
        from api.services import folder_access
        pid = folder_access.video_poster(area_name, rel) if folder_access.shared(area_name) else None
        if pid and folder_access.poster_path(pid).is_file():
            return scaled(folder_access.poster_path(pid), width)
    return scaled(path, width)


def scaled(path: Path, width: int, png: bool = False) -> Path:
    """A JPEG copy of the picture at `path` (a PNG, keeping what is
    see-through, with `png`), made the first time it is asked for. The
    caller has checked the path is one it may show. From an .ico ffmpeg
    takes the largest of the sizes in it."""
    w = next((x for x in WIDTHS if x >= width), WIDTHS[-1])
    st = path.stat()
    ext = ".png" if png else ".jpg"
    key = hashlib.sha1(f"{path}|{st.st_size}|{int(st.st_mtime)}|{w}{ext if png else ''}".encode()).hexdigest()
    out = THUMB_DIR / key[:2] / f"{key}{ext}"
    if out.is_file():
        return out
    with _locks_lock:
        lock = _locks.setdefault(key, threading.Lock())
    with lock:
        if out.is_file():
            return out
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_suffix(".tmp" + ext)
        with _working:
            r = subprocess.run(
                [FFMPEG, "-nostdin", "-v", "error", "-y", "-i", str(path), "-frames:v", "1",
                 # Never larger than the picture; keeps its shape.
                 "-vf", f"scale='min({w},iw)':-2", *([] if png else ["-q:v", "4"]), str(tmp)],
                capture_output=True, text=True, timeout=60)
        if r.returncode or not tmp.is_file():
            tmp.unlink(missing_ok=True)
            raise PrepError(f"could not make a thumbnail: {r.stderr.strip()[:200]}", 500)
        tmp.replace(out)
    with _locks_lock:
        _locks.pop(key, None)
    return out
