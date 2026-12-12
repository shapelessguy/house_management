"""Each user's bin, in Documents and in Images: `Documents/<user>/.bin`
(EARTH.md, "The bin") and `Images/<user>/.bin` -- one Bin per library
(DOCUMENTS, IMAGES), the same in both.

Nothing deleted from a user's own folder is gone at once: the Documents tab
(movie_prep.delete_entry) and the WebDAV drive (a DELETE, which nginx hands
to the API instead of rclone: main.py `earth_delete`) both move it here, and
so does the phone's sync, which deletes through the drive. It goes for good
after KEEP_DAYS, or when the user empties the bin or deletes it from there.

A batch is one folder of the bin, named after when it started
("2026-12-11_14-03-22"), holding what was deleted at its own path in the
user's folder: `.bin/<batch>/Work/report.pdf` was `Work/report.pdf`. One
batch takes every delete of the same user until a minute goes by without
one, so a folder the phone deleted file by file is one batch, not hundreds.
Its MANIFEST lists what was deleted ("Work" for a whole folder, not each
file in it), which is what the bin shows and puts back.

A folder with no file anywhere in it is just deleted: there is nothing to
keep. The bin is left out of the drive (docker-compose.yml, earth-dav),
of the Documents tab's listings (movie_prep.SERVER_FILES) and so of the
phone's sync.
"""
import json
import os
import shutil
import threading
import time
from datetime import datetime
from pathlib import Path

from api.config import DOCUMENTS_DIR, IMAGE_DIR

BIN = ".bin"
MANIFEST = ".cyanbin.json"
# The phone sync's marker (android_wrapper Sync.kt): nothing to keep.
MARKER = ".cyansync"
KEEP_DAYS = 90
# Deletes this close together go to the same batch.
BATCH_GAP = 60
_STAMP = "%Y-%m-%d_%H-%M-%S"

class BinError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def _clean(rel: str) -> str:
    parts = [p for p in (rel or "").strip().strip("/").split("/") if p]
    if any(p in (".", "..") for p in parts):
        raise BinError("bad path")
    return "/".join(parts)

def _inside(base: Path, rel: str) -> Path:
    """`base/rel`, refusing anything outside `base`. The last part is not
    followed: a link is the link, not what it points to."""
    b = base.resolve()
    if not rel:
        return b
    p = (b / rel).parent.resolve() / (b / rel).name
    if b != p.parent and b not in p.parent.parents:
        raise BinError("outside your folder", 403)
    return p

def _fits(batch: Path, rel: str) -> bool:
    """Whether `rel` can go into `batch`: not there yet, and no file of the
    batch where one of its folders would be."""
    if (batch / rel).exists() or (batch / rel).is_symlink():
        return False
    p = (batch / rel).parent
    while p != batch:
        if (p.exists() or p.is_symlink()) and (p.is_symlink() or not p.is_dir()):
            return False
        p = p.parent
    return True

def _has_files(p: Path) -> bool:
    if not p.is_dir() or p.is_symlink():
        return True
    for _, _, files in os.walk(p):
        if files:
            return True
    return False

def _manifest(batch: Path) -> dict:
    try:
        data = json.loads((batch / MANIFEST).read_text())
        if isinstance(data.get("items"), list):
            return data
    except (OSError, ValueError):
        pass
    return {"at": _batch_time(batch), "items": []}

def _write_manifest(batch: Path, data: dict) -> None:
    tmp = batch / (MANIFEST + ".tmp")
    tmp.write_text(json.dumps(data, indent=1))
    os.replace(tmp, batch / MANIFEST)

def _batch_time(batch: Path) -> float:
    try:
        return datetime.strptime(batch.name[:19], _STAMP).timestamp()
    except ValueError:
        try:
            return batch.stat().st_mtime
        except OSError:
            return time.time()

def _prune_empty(top: Path, start: Path) -> None:
    """Removes the empty folders from `start` up to (not including) `top`."""
    p = start
    while p != top and top in p.parents:
        try:
            p.rmdir()
        except OSError:
            return
        p = p.parent

def _size(p: Path) -> tuple[int, int]:
    """(files, bytes) under `p`."""
    if not p.is_dir() or p.is_symlink():
        try:
            return 1, p.lstat().st_size
        except OSError:
            return 0, 0
    n = total = 0
    for dirpath, _, names in os.walk(p):
        for name in names:
            if name in (MANIFEST, MANIFEST + ".tmp"):
                continue
            try:
                total += os.lstat(os.path.join(dirpath, name)).st_size
                n += 1
            except OSError:
                pass
    return n, total

def _items(batch: Path) -> list[str]:
    """What the batch holds: its manifest's items still there; without a
    manifest (put there by hand), its files."""
    items = [i for i in _manifest(batch).get("items", []) if isinstance(i, str) and (batch / i).exists()]
    # Something deleted inside a folder deleted later in the same batch: one item.
    items = sorted(set(items))
    items = [i for i in items if not any(i.startswith(o + "/") for o in items)]
    if items:
        return items
    out = []
    for dirpath, _, names in os.walk(batch):
        for name in names:
            rel = os.path.relpath(os.path.join(dirpath, name), batch)
            if rel != MANIFEST and rel != MANIFEST + ".tmp":
                out.append(rel)
    return sorted(out)

def _free_name(p: Path) -> Path:
    """`p`, or "name (restored).ext", "name (restored 2).ext"... if taken."""
    if not p.exists() and not p.is_symlink():
        return p
    stem, suffix = (p.name, "") if p.is_dir() else (p.stem, p.suffix)
    n = 1
    while True:
        tag = " (restored)" if n == 1 else f" (restored {n})"
        q = p.with_name(f"{stem}{tag}{suffix}")
        if not q.exists() and not q.is_symlink():
            return q
        n += 1


def _changed(path: Path) -> None:
    """Tell the listings that something under `path` came or went. The
    file watcher (fs_watch) would usually notice, but it skips names
    starting with a dot -- a restored .Trash-1000 stayed out of sight."""
    from api.services import movie_prep
    movie_prep._bump(path)


class Bin:
    """The bins of one library: each user's in their own folder of it."""

    def __init__(self, root, label: str):
        self.root = root            # () -> the library's folder, or None
        self.label = label
        self._lock = threading.RLock()
        # user -> (batch name, monotonic time of its last delete)
        self._open: dict[str, tuple[str, float]] = {}

    def home(self, user: str) -> Path:
        root = self.root()
        if root is None or not user or "/" in user or user.startswith("."):
            raise BinError(f"no {self.label}", 404)
        return root / user

    def bin_dir(self, user: str) -> Path:
        return self.home(user) / BIN

    def _new_batch(self, user: str) -> Path:
        base = self.bin_dir(user)
        name = datetime.now().strftime(_STAMP)
        batch, n = base / name, 1
        while batch.exists():
            n += 1
            batch = base / f"{name}-{n}"
        batch.mkdir(parents=True)
        _write_manifest(batch, {"at": time.time(), "items": []})
        return batch

    def to_bin(self, user: str, rel: str) -> dict:
        """Moves `rel` (a file or folder of the user's own folder) to the bin.
        Something in the bin itself is deleted for good. What it was, as
        movie_prep.delete_entry answers."""
        rel = _clean(rel)
        if not rel:
            raise BinError("that is your folder itself, not something in it", 403)
        root = self.home(user)
        path = _inside(root, rel)
        if not path.exists() and not path.is_symlink():
            raise BinError(f"no such file or folder: {rel}", 404)
        is_dir = path.is_dir() and not path.is_symlink()
        files = [p for p in path.rglob("*") if p.is_file()] if is_dir else [path]
        size = 0
        for p in files:
            try:
                size += p.lstat().st_size
            except OSError:
                pass
        answer = {"removed": path.name, "path": rel, "is_dir": is_dir, "files": len(files), "size": size}

        if rel.split("/")[0] == BIN or rel == MARKER or not _has_files(path):
            if is_dir:
                shutil.rmtree(path)
            else:
                path.unlink()
            if rel.split("/")[0] == BIN:
                _prune_empty(_inside(root, BIN), path.parent)
            return {**answer, "bin": False}

        with self._lock:
            now = time.monotonic()
            last = self._open.get(user)
            batch = self.bin_dir(user) / last[0] if last and now - last[1] < BATCH_GAP else None
            if batch is None or not batch.is_dir() or not _fits(batch, rel):
                batch = self._new_batch(user)
            dest = batch / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            os.rename(path, dest)
            _changed(path.parent)
            data = _manifest(batch)
            data["items"].append(rel)
            _write_manifest(batch, data)
            self._open[user] = (batch.name, now)
        return {**answer, "bin": True, "batch": batch.name}

    def _batches(self, user: str) -> list[Path]:
        base = self.bin_dir(user)
        if not base.is_dir():
            return []
        return sorted((p for p in base.iterdir() if p.is_dir()), key=lambda p: p.name, reverse=True)

    def listing(self, user: str) -> dict:
        batches, total = [], 0
        for b in self._batches(user):
            items = []
            for rel in _items(b):
                p = b / rel
                n, size = _size(p)
                items.append({"path": rel, "is_dir": p.is_dir() and not p.is_symlink(), "files": n, "size": size,
                              "back": not (self.home(user) / rel).exists()})
            if not items:
                continue
            size = sum(i["size"] for i in items)
            total += size
            at = _manifest(b).get("at") or _batch_time(b)
            batches.append({"id": b.name, "at": at, "expires": at + KEEP_DAYS * 86400, "items": items,
                            "files": sum(i["files"] for i in items), "size": size})
        return {"days": KEEP_DAYS, "size": total, "batches": batches}

    def _batch(self, user: str, batch_id: str) -> Path:
        if not batch_id or "/" in batch_id or batch_id.startswith("."):
            raise BinError("bad batch")
        b = self.bin_dir(user) / batch_id
        if not b.is_dir():
            raise BinError("no such batch in the bin", 404)
        return b

    def _forget(self, user: str, batch: Path, rel: str) -> None:
        """`rel` has left the batch: out of its manifest, the batch gone if empty."""
        data = _manifest(batch)
        data["items"] = [i for i in data.get("items", []) if i != rel and not i.startswith(rel + "/")]
        _prune_empty(batch, (batch / rel).parent)
        if not _items(batch):
            shutil.rmtree(batch, ignore_errors=True)
            if self._open.get(user, ("",))[0] == batch.name:
                self._open.pop(user, None)
        else:
            _write_manifest(batch, data)

    def restore(self, user: str, batch_id: str, rel: str | None = None) -> list[dict]:
        """Puts back one item of a batch (or all of them) where it was; under
        another name ("(restored)") if something has taken its place since."""
        with self._lock:
            b = self._batch(user, batch_id)
            items = _items(b)
            if rel is not None:
                rel = _clean(rel)
                if rel not in items:
                    raise BinError("not in this batch", 404)
                items = [rel]
            root = self.home(user)
            done = []
            for item in items:
                src = _inside(b, item)
                dest = _free_name(_inside(root, item))
                dest.parent.mkdir(parents=True, exist_ok=True)
                os.rename(src, dest)
                _changed(dest.parent)
                self._forget(user, b, item)
                done.append({"path": item, "to": str(dest.relative_to(root.resolve()))})
            return done

    def delete(self, user: str, batch_id: str, rel: str | None = None) -> dict:
        """One item of a batch, or the whole batch, deleted for good."""
        with self._lock:
            b = self._batch(user, batch_id)
            if rel is None:
                n, size = _size(b)
                shutil.rmtree(b)
                if self._open.get(user, ("",))[0] == b.name:
                    self._open.pop(user, None)
                return {"files": n, "size": size}
            rel = _clean(rel)
            if rel not in _items(b):
                raise BinError("not in this batch", 404)
            p = _inside(b, rel)
            n, size = _size(p)
            if p.is_dir() and not p.is_symlink():
                shutil.rmtree(p)
            else:
                p.unlink()
            self._forget(user, b, rel)
            return {"files": n, "size": size}

    def empty(self, user: str) -> dict:
        n = size = 0
        with self._lock:
            for b in self._batches(user):
                bn, bs = _size(b)
                shutil.rmtree(b, ignore_errors=True)
                n, size = n + bn, size + bs
            self._open.pop(user, None)
        return {"files": n, "size": size}

    def purge_old(self) -> int:
        """Deletes every user's batches older than KEEP_DAYS; how many."""
        top = self.root()
        if top is None or not top.is_dir():
            return 0
        limit = time.time() - KEEP_DAYS * 86400
        gone = 0
        for d in top.iterdir():
            if d.name.startswith(".") or not (d / BIN).is_dir():
                continue
            with self._lock:
                for b in self._batches(d.name):
                    if (_manifest(b).get("at") or _batch_time(b)) < limit:
                        shutil.rmtree(b, ignore_errors=True)
                        gone += 1
        return gone

    def start_purge(self) -> None:
        """purge_old now and then every six hours, in the background."""
        def loop():
            while True:
                try:
                    self.purge_old()
                except Exception:
                    pass
                time.sleep(6 * 3600)
        threading.Thread(target=loop, name=f"{self.label.lower()}-bin-purge", daemon=True).start()


DOCUMENTS = Bin(lambda: DOCUMENTS_DIR, "Documents")
IMAGES = Bin(lambda: IMAGE_DIR, "Images")

# Documents', as the module itself (earth_dav, the Documents tab).
home, bin_dir, to_bin, listing = DOCUMENTS.home, DOCUMENTS.bin_dir, DOCUMENTS.to_bin, DOCUMENTS.listing
restore, delete, empty = DOCUMENTS.restore, DOCUMENTS.delete, DOCUMENTS.empty
purge_old, start_purge = DOCUMENTS.purge_old, DOCUMENTS.start_purge
