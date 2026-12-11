"""How much each user may still put into Images and Documents.

A user's space in each is given in users.json (`image_allocation`,
`doc_allocation`, in GB of 1024³ bytes: api/auth.py). What they may still
put there is the smaller of what is left of it and what is left on the
disk the library is on, less DISK_RESERVE that always stays free.

Whose space a file takes:
  * Documents: the user whose folder it is in (Documents/<user>), the bin
    (.bin) and uploads under way included.
  * Images: the owner of the folder it is in (the nearest `owner` in the
    rules up from it, folder_access.py); a file loose at the top, whoever
    put it there. Something with no owner at all is nobody's, and what is
    put there is charged to whoever puts it.

What each user has is counted by walking the library -- a second or so for
twenty thousand pictures -- again after any change this process makes
(movie_prep.version) and at least every RECOUNT_SECONDS, as the WebDAV
drive and Earth's share change Documents behind its back. What was let in
since the last count is added on top until the next one, and so is what
uploads under way (api/services/uploads.py) were promised and have not
sent yet: two uploads started side by side cannot both take the last GB.
"""
import json
import os
import shutil
import threading
import time
from pathlib import Path

from api import auth
from api.services import folder_access, movie_prep

GB = 1024 ** 3
RECOUNT_SECONDS = 60
# Never handed out: the disk keeps this much free whatever the allocations.
DISK_RESERVE = 20 * GB
SPACE = {":images": auth.IMAGE_ALLOCATION, ":documents": auth.DOC_ALLOCATION}


class QuotaError(Exception):
    """Not enough space for what was asked. 507 (Insufficient Storage)."""
    def __init__(self, message: str, status_code: int = 507):
        super().__init__(message)
        self.status_code = status_code


_lock = threading.Lock()
# area -> (version, time counted, {owner: bytes})
_counts: dict[str, tuple[int, float, dict[str | None, int]]] = {}
# (area, owner) -> bytes let in since that area was last counted
_granted: dict[tuple[str, str | None], int] = {}


def applies(area: str) -> bool:
    return area in SPACE


def _root(area: str) -> Path:
    return folder_access.LIBRARIES[area]


def owner(area: str, folder: str, name: str = "") -> str | None:
    """Whose space something put into `folder` (a folder of the library,
    "" its top) takes -- `name`, when it is a file loose at the top."""
    folder = folder.strip("/")
    if area == folder_access.PRIVATE:
        return folder.split("/")[0] or None
    if not folder:
        return folder_access.top_file_owner(area, name) if name else None
    for _rel, rule in reversed(folder_access._chain(area, folder)):
        if rule.get("owner"):
            return str(rule["owner"])
    return None


def _size(path: str) -> int:
    try:
        return os.lstat(path).st_size
    except OSError:
        return 0


def _walk(area: str) -> dict[str | None, int]:
    root = _root(area)
    out: dict[str | None, int] = {}
    if not root.is_dir():
        return out
    if area == folder_access.PRIVATE:
        for top in os.scandir(root):
            if top.is_dir(follow_symlinks=False):
                total = 0
                for d, _dirs, files in os.walk(top.path):
                    total += sum(_size(os.path.join(d, f)) for f in files)
                out[top.name] = total
        return out
    # Images: each folder's owner is its own rule's, else its parent's.
    tops = (folder_access._rule(area, "") or {}).get("files") or {}
    owners: dict[str, str | None] = {str(root): None}
    for d, dirs, files in os.walk(root):
        here = owners.get(d)
        if d != str(root):
            rule = folder_access._rule(area, os.path.relpath(d, root).replace(os.sep, "/")) or {}
            here = str(rule["owner"]) if rule.get("owner") else here
            owners[d] = here
        for sub in dirs:
            owners[os.path.join(d, sub)] = here
        for f in files:
            who = tops.get(f) if d == str(root) else here
            out[who] = out.get(who, 0) + _size(os.path.join(d, f))
    return out


def _used_counts(area: str) -> dict[str | None, int]:
    v = movie_prep.version()
    with _lock:
        hit = _counts.get(area)
        if hit and hit[0] == v and time.monotonic() - hit[1] < RECOUNT_SECONDS:
            return hit[2]
    counted = _walk(area)
    with _lock:
        _counts[area] = (v, time.monotonic(), counted)
        for k in [k for k in _granted if k[0] == area]:
            del _granted[k]
    return counted


def _pending(area: str) -> dict[str | None, int]:
    """What uploads under way into `area` still have to send, by owner."""
    from api.services import uploads
    out: dict[str | None, int] = {}
    root = _root(area)
    for path in uploads._state_dir().glob("*.json"):
        try:
            s = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if s.get("done") or s.get("area") != area or not isinstance(s.get("length"), int):
            continue
        left = max(0, s["length"] - _size(s.get("part", "")))
        try:
            rel = Path(s["target"]).relative_to(root).as_posix()
        except (KeyError, ValueError):
            continue
        folder, _, name = rel.rpartition("/")
        who = owner(area, folder, name)
        out[who] = out.get(who, 0) + left
    return out


def used(area: str, who: str | None) -> int:
    """What `who` has in `area` now, uploads under way at what they will be."""
    counted = _used_counts(area).get(who, 0)
    with _lock:
        granted = _granted.get((area, who), 0)
    return counted + granted + _pending(area).get(who, 0)


def _disk_free(area: str) -> int:
    try:
        free = shutil.disk_usage(_root(area)).free
    except OSError:
        return 0
    with _lock:
        granted = sum(n for (a, _w), n in _granted.items() if a == area)
    return max(0, free - DISK_RESERVE - granted - sum(_pending(area).values()))


def free(area: str, who: str | None) -> dict:
    """`who`'s space in `area`: given, used, and what they may still put
    there (the smaller of what is left of it and of the disk), in bytes."""
    given = int(auth._allocation(who, SPACE[area]) * GB) if who else 0
    have = used(area, who)
    disk = _disk_free(area)
    return {"given": given, "used": have, "disk": disk, "free": max(0, min(given - have, disk))}


def check(user: str, area: str, folder: str, size: int, name: str = "", replacing: int = 0,
          hold: bool = True, charge: str | None = None) -> None:
    """Let `size` more bytes into `folder` of `area` (in place of `replacing`
    bytes of a file it overwrites), or raise QuotaError. Charged to the
    folder's owner, or to `user` where it has none; let in, it counts from
    now on (until the next count, which sees it) -- unless `hold` is false:
    an upload's own state counts what it still has to send (_pending)."""
    if not applies(area):
        return
    who = charge or owner(area, folder, name) or user
    need = max(0, size - replacing)
    f = free(area, who)
    if need > f["free"]:
        library = "Documents" if area == folder_access.PRIVATE else "Images"
        if f["free"] >= f["disk"] and f["disk"] < f["given"] - f["used"]:
            raise QuotaError(f"Not enough space on the disk: {_gb(need)} needed, {_gb(f['disk'])} free")
        whose = "your" if who == user else f"{who}'s"
        raise QuotaError(f"Not enough space in {whose} {library}: {_gb(need)} needed, "
                         f"{_gb(f['free'])} free of {_gb(f['given'])}")
    if hold:
        with _lock:
            _granted[(area, who)] = _granted.get((area, who), 0) + need


def owner_of_moved(area: str, path: str, to: str, user: str) -> str | None:
    """Whose space `path` of `area` takes once moved into folder `to`: a
    folder with an owner of its own keeps it (its rule goes with it), the
    rest takes the new folder's -- or the mover's, where it has none."""
    if area != folder_access.PRIVATE and area in SPACE:
        mine = (folder_access._rule(area, path.strip("/")) or {}).get("owner")
        if mine:
            return str(mine)
    return owner(area, to, path.rstrip("/").rpartition("/")[2]) or user


def moving_in(user: str, area: str, path: str, to_area: str, to: str, replacing: int = 0) -> None:
    """Room in `to_area` for `path` of `area`, moved into `to` there. Nothing
    to check when it stays in the same space (same library, same owner)."""
    if not applies(to_area):
        return
    folder, _, name = path.strip("/").rpartition("/")
    new = owner_of_moved(to_area, path, to, user) if area == to_area else (owner(to_area, to, name) or user)
    if area == to_area:
        old = owner_of_moved(area, path, folder, user) if area != folder_access.PRIVATE else owner(area, folder, name)
        if old == new:
            return
    size = tree_size(movie_prep.resolve_entry(area, path))
    check(user, to_area, to, size, name=name, replacing=replacing, charge=new)


def tree_size(path: Path) -> int:
    """A file's size, or everything under a folder."""
    if path.is_file():
        return _size(str(path))
    return sum(_size(os.path.join(d, f)) for d, _dirs, files in os.walk(path) for f in files)


def _gb(n: int) -> str:
    if n >= GB:
        return f"{n / GB:.1f} GB"
    return f"{n / 1024 ** 2:.0f} MB"
