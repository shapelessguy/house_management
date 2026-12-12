"""The bin of Images: `Images/.bin` (doc_bin.py is the same for Documents).

Nothing deleted from Images through CyanHouse is gone at once
(movie_prep.delete_entry moves it here). It goes for good after KEEP_DAYS,
or when its deleter empties their bin or deletes it from there.

Images is shared, unlike each user's Documents, so the bin is one for the
whole library, in batches of one user each: a batch is a folder of the bin
named after when it started and who deleted ("2026-12-11_14-03-22_cian_cl"),
holding what was deleted at its own path in Images
(`.bin/<batch>/Trips/IMG_1.jpg` was `Trips/IMG_1.jpg`), with its MANIFEST
saying what and by whom. Each user's bin shows only what they deleted:
deleting needed "manage" on it, so nothing shows that they could not see.
A folder's rule file (folder_access SIDE) and its thumbnail choices go and
come back with it.

Hidden from the Images listings like Documents' (movie_prep.SERVER_FILES).
"""
import shutil
import threading
import time
from datetime import datetime
from pathlib import Path

from api.config import IMAGE_DIR
from api.services.doc_bin import (
    BATCH_GAP, BIN, KEEP_DAYS, MANIFEST, BinError, _STAMP, _batch_time, _clean, _fits, _free_name, _has_files,
    _inside, _items, _manifest, _prune_empty, _size, _write_manifest,
)

AREA = ":images"

_lock = threading.RLock()
# user -> (batch name, monotonic time of its last delete)
_open: dict[str, tuple[str, float]] = {}


def root() -> Path:
    if IMAGE_DIR is None:
        raise BinError("no Images", 404)
    return IMAGE_DIR


def bin_dir() -> Path:
    return root() / BIN


def _user_ok(user: str) -> str:
    if not user or "/" in user or user.startswith("."):
        raise BinError("bad user", 400)
    return user


def _new_batch(user: str) -> Path:
    base = bin_dir()
    name = f"{datetime.now().strftime(_STAMP)}_{user}"
    batch, n = base / name, 1
    while batch.exists():
        n += 1
        batch = base / f"{name}-{n}"
    batch.mkdir(parents=True)
    _write_manifest(batch, {"at": time.time(), "by": user, "items": []})
    return batch


def to_bin(user: str, rel: str) -> dict:
    """Moves `rel` (a file or folder of Images) to `user`'s part of the bin.
    What it was, as movie_prep.delete_entry answers."""
    user = _user_ok(user)
    rel = _clean(rel)
    if "/" not in rel or rel.split("/")[0] == BIN:
        raise BinError("not something to delete", 403)
    top = root()
    path = _inside(top, rel)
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

    if not _has_files(path):
        shutil.rmtree(path)        # an empty folder: nothing to keep
        return {**answer, "bin": False}

    with _lock:
        now = time.monotonic()
        last = _open.get(user)
        batch = bin_dir() / last[0] if last and now - last[1] < BATCH_GAP else None
        if batch is None or not batch.is_dir() or not _fits(batch, rel):
            batch = _new_batch(user)
        dest = batch / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        path.rename(dest)
        data = _manifest(batch)
        data["items"].append(rel)
        _write_manifest(batch, data)
        _open[user] = (batch.name, now)
    return {**answer, "bin": True, "batch": batch.name}


def _by(batch: Path) -> str | None:
    return _manifest(batch).get("by")


def _batches(user: str | None = None) -> list[Path]:
    base = bin_dir()
    if not base.is_dir():
        return []
    out = [p for p in base.iterdir() if p.is_dir() and (user is None or _by(p) == user)]
    return sorted(out, key=lambda p: p.name, reverse=True)


def listing(user: str) -> dict:
    user = _user_ok(user)
    top = root()
    batches, total = [], 0
    for b in _batches(user):
        items = []
        for rel in _items(b):
            p = b / rel
            n, size = _size(p)
            items.append({"path": rel, "is_dir": p.is_dir() and not p.is_symlink(), "files": n, "size": size,
                          "back": not (top / rel).exists()})
        if not items:
            continue
        size = sum(i["size"] for i in items)
        total += size
        at = _manifest(b).get("at") or _batch_time(b)
        batches.append({"id": b.name, "at": at, "expires": at + KEEP_DAYS * 86400, "items": items,
                        "files": sum(i["files"] for i in items), "size": size})
    return {"days": KEEP_DAYS, "size": total, "batches": batches}


def _batch(user: str, batch_id: str) -> Path:
    if not batch_id or "/" in batch_id or batch_id.startswith("."):
        raise BinError("bad batch")
    b = bin_dir() / batch_id
    # Someone else's batch is not there, as far as this user knows.
    if not b.is_dir() or _by(b) != user:
        raise BinError("no such batch in the bin", 404)
    return b


def _forget(user: str, batch: Path, rel: str) -> None:
    data = _manifest(batch)
    data["items"] = [i for i in data.get("items", []) if i != rel and not i.startswith(rel + "/")]
    _prune_empty(batch, (batch / rel).parent)
    if not _items(batch):
        shutil.rmtree(batch, ignore_errors=True)
        if _open.get(user, ("",))[0] == batch.name:
            _open.pop(user, None)
    else:
        _write_manifest(batch, data)


def restore(user: str, batch_id: str, rel: str | None = None) -> list[dict]:
    """Puts back one item of a batch (or all of it) where it was; under
    another name ("(restored)") if something has taken its place since.
    What was at the top of Images, or in a user's folder that is not there
    any more, goes into the restorer's own folder."""
    from api.services import folder_access
    user = _user_ok(user)
    with _lock:
        b = _batch(user, batch_id)
        items = _items(b)
        if rel is not None:
            rel = _clean(rel)
            if rel not in items:
                raise BinError("not in this batch", 404)
            items = [rel]
        top = root()
        done = []
        for item in items:
            src = _inside(b, item)
            home = item.split("/")[0]
            if "/" not in item or not (top / home).is_dir():
                folder_access.ensure_home(user, AREA)
                dest = _free_name(_inside(top, f"{user}/{item.rsplit('/', 1)[-1]}"))
            else:
                dest = _free_name(_inside(top, item))
            dest.parent.mkdir(parents=True, exist_ok=True)
            src.rename(dest)
            _forget(user, b, item)
            to = str(dest.relative_to(top.resolve()))
            done.append({"path": item, "to": to})
        return done


def delete(user: str, batch_id: str, rel: str | None = None) -> dict:
    """One item of a batch, or the whole batch, deleted for good."""
    user = _user_ok(user)
    with _lock:
        b = _batch(user, batch_id)
        if rel is None:
            n, size = _size(b)
            shutil.rmtree(b)
            if _open.get(user, ("",))[0] == b.name:
                _open.pop(user, None)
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
        _forget(user, b, rel)
        return {"files": n, "size": size}


def empty(user: str) -> dict:
    user = _user_ok(user)
    n = size = 0
    with _lock:
        for b in _batches(user):
            bn, bs = _size(b)
            shutil.rmtree(b, ignore_errors=True)
            n, size = n + bn, size + bs
        _open.pop(user, None)
    return {"files": n, "size": size}


def purge_old() -> int:
    """Deletes the batches older than KEEP_DAYS; how many."""
    if IMAGE_DIR is None or not (IMAGE_DIR / BIN).is_dir():
        return 0
    limit = time.time() - KEEP_DAYS * 86400
    gone = 0
    with _lock:
        for b in _batches():
            if (_manifest(b).get("at") or _batch_time(b)) < limit:
                shutil.rmtree(b, ignore_errors=True)
                gone += 1
    return gone


def start_purge() -> None:
    """purge_old now and then every six hours, in the background."""
    def loop():
        while True:
            try:
                purge_old()
            except Exception:
                pass
            time.sleep(6 * 3600)
    threading.Thread(target=loop, name="images-bin-purge", daemon=True).start()
