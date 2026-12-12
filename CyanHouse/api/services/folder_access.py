"""Who may see and change which folder of the shared libraries: Images
(its albums) and Documents.

Documents is simple: every user has a folder of their own at its top,
named after them (Documents/<user>, made on first use), and nobody sees or
touches anyone else's -- no rules, no sharing, nothing at the top but their
folder (PRIVATE, below). The same folder is their WebDAV drive and, on the
PC, E:\\Shared\\<user> (EARTH.md). The rest of this text is Images':

The rule for a folder lives in the folder itself, in a hidden file
(`.cyanhouse.json`), so it goes wherever the folder goes — renamed, moved —
with nothing to keep in step elsewhere:

    {"visibility": "shared", "people": {"giulioppis": "see"}}

Like Documents, the top of Images holds one folder per user, named after
them (ensure_home: made by CyanHouse, private to start with), and nothing
else: nobody makes, renames, moves or deletes anything there, nor puts a
file there. Everything in a user's folder is theirs -- whoever put it there
-- and takes their space (quota.py): they manage it all and decide who else
may see or change any of it.

  * visibility — "public" (everyone with the Media panel sees it), "shared"
    (only the owner and `people`) or "private" (only the owner).
  * people — what others may do there: "see", "add" (put photos in, make
    folders) or "manage" (also rename, move and delete). In a public folder
    it can only raise someone above "see".

A folder with no visibility of its own follows the nearest folder above it
that has one; with none anywhere up to the user's folder, it is private.
Everyone sees the top itself, listing only the folders they may see. Nobody
sees past a rule: there is no admin over the albums, and `publish` gives
nothing here.

Every function takes the library by its area key (LIBRARIES).

A folder of Documents may be encrypted -- a vault (VAULT.md): its files
and names are encrypted by the browser or the app, and the server holds
nothing that decrypts them. A vault is private to its owner and stays so;
its vault file (VAULT) sits in its top folder, and everything under that
folder is part of it.
"""
import json
import os
import secrets
import threading
from pathlib import Path

from api.auth import USERS, may_see_media, visible_panels
from api.config import API_DATA_DIR, DOCUMENTS_DIR, IMAGE_DIR

SIDE = ".cyanhouse.json"
VAULT = ".cyanhouse-vault.json"
# Files the server keeps for itself in a folder: never listed, and never
# renamed, moved, deleted or overwritten through the file endpoints.
PROTECTED = {SIDE, VAULT}
VAULT_AREA = ":documents"
# The library where each user has only their own folder, Documents/<user>,
# and the rules below do not apply.
PRIVATE = ":documents"
# The libraries these rules apply to, by area key (api/services/movie_prep.py).
LIBRARIES = {":images": IMAGE_DIR, ":documents": DOCUMENTS_DIR}
LEVELS = ("none", "see", "add", "manage")
MODES = ("public", "shared", "private")

_cache: dict[str, tuple[float, dict | None]] = {}
_lock = threading.Lock()


class AccessError(Exception):
    def __init__(self, message: str, status_code: int = 403):
        super().__init__(message)
        self.status_code = status_code


def _rank(level: str | None) -> int:
    return LEVELS.index(level) if level in LEVELS else 0


def shared(area: str) -> bool:
    """Whether `area` is a library whose folders carry these rules."""
    return LIBRARIES.get(area) is not None


def _dir(area: str, rel: str) -> Path:
    root = LIBRARIES[area]
    return root / rel if rel else root


def _rule(area: str, rel: str) -> dict | None:
    """The rule file of one folder, if it has one — read again only when it
    changed."""
    side = _dir(area, rel) / SIDE
    try:
        mtime = side.stat().st_mtime
    except OSError:
        return None
    key = str(side)
    with _lock:
        hit = _cache.get(key)
        if hit and hit[0] == mtime:
            return hit[1]
    try:
        data = json.loads(side.read_text(encoding="utf-8"))
        data = data if isinstance(data, dict) else None
    except (OSError, ValueError):
        data = None
    with _lock:
        _cache[key] = (mtime, data)
    return data


def _chain(area: str, folder: str) -> list[tuple[str, dict]]:
    """The rules from the user's folder down to `folder`, inclusive."""
    parts = [p for p in folder.split("/") if p]
    out = []
    for i in range(1, len(parts) + 1):
        rel = "/".join(parts[:i])
        r = _rule(area, rel)
        if r:
            out.append((rel, r))
    return out


def _home(path: str) -> str | None:
    """Whose folder `path` is in: its first part."""
    parts = [p for p in path.split("/") if p]
    return parts[0] if parts else None


def ensure_home(user: str, area: str = PRIVATE) -> None:
    """`user`'s own folder of a library, made if it is not there yet --
    only while the library itself is there (the drive is mounted). In
    Images it starts private."""
    root = LIBRARIES.get(area)
    if not root or not user or "/" in user or user.startswith(".") or not root.is_dir():
        return
    home = root / user
    if home.is_dir():
        return
    home.mkdir(exist_ok=True)
    if area != PRIVATE:
        (home / SIDE).write_text(json.dumps({"visibility": "private"}, indent=2), encoding="utf-8")


def ensure_homes() -> None:
    """A folder in Images for everyone who may see it (at start-up)."""
    if LIBRARIES.get(":images") is None:
        return
    for name in users(":images"):
        try:
            ensure_home(name, ":images")
        except OSError:
            pass


def access(user: str, area: str, folder: str) -> dict:
    """What `user` may do in `folder` (a folder of the library, "" the top),
    and what the folder is: its mode, its owner, where its visibility comes
    from, and whether this user may change it."""
    if area == PRIVATE:
        home = _home(folder)
        level = "see" if home is None else ("manage" if home == user else "none")
        if any(part in (".", "..") for part in folder.split("/")):
            level = "none"
        return {"mode": "private", "owner": home, "level": level, "from": None, "can_share": False,
                "home": home is not None and "/" not in folder.strip("/")}
    if any(part in (".", "..") for part in folder.split("/")):
        return {"mode": "private", "owner": None, "level": "none", "from": None,
                "can_share": False, "home": False}
    home = _home(folder)
    if home is not None and (home.startswith(".") or ".bin" in folder.split("/")):
        # The server's own, and a user's bin (.bin): nobody's to open by
        # path -- a deleted folder's rule goes into the bin with it, and must
        # not keep showing it to whoever it was shared with.
        return {"mode": "private", "owner": None, "level": "none", "from": None,
                "can_share": False, "home": False}
    if home is None:
        # The top: everyone sees it (the folders in it say what they show),
        # nobody changes it.
        return {"mode": "public", "owner": None, "level": "see", "from": None,
                "can_share": False, "home": False}
    chain = _chain(area, folder)
    vis = next(((rel, r) for rel, r in reversed(chain) if r.get("visibility") in MODES), None)
    mode = vis[1]["visibility"] if vis else "private"
    people = (vis[1].get("people") or {}) if vis else {}
    mine = people.get(user)
    if mode == "public":
        level = "see"
        if _rank(mine) > _rank(level):
            level = mine
    elif mode == "shared":
        level = mine if mine in LEVELS else "none"
    else:
        level = "none"
    # A user manages their folder and everything in it.
    manages = home == user
    if manages:
        level = "manage"
    return {
        "mode": mode,
        "owner": home,
        "level": level,
        # Where the visibility is set: here, or inherited from a folder above.
        "from": vis[0] if vis else None,
        "can_share": manages,
        # A user's folder itself: it stays where it is, under its name.
        "home": "/" not in folder.strip("/"),
    }


_files_lock = threading.Lock()


def _change_record(area: str, folder: str, key: str, change) -> None:
    """Edit one per-file record of a folder's rule file (`files`, `frames`),
    `change(record)` in place; the file goes when nothing is left in it."""
    with _files_lock:
        rule = rule_here(area, folder)
        record = dict(rule.get(key) or {})
        change(record)
        if record:
            rule[key] = record
        else:
            rule.pop(key, None)
        side = _dir(area, folder) / SIDE
        if rule:
            side.write_text(json.dumps(rule, indent=2), encoding="utf-8")
        elif side.exists():
            side.unlink()


def owns_file(user: str, area: str, rel: str) -> bool:
    """Whether `user` owns the file `rel`: it is in their folder -- being
    given "manage" on it is not owning it."""
    return "/" in rel.strip("/") and _home(rel) == user


# ── a video's thumbnail: a frame of it its owner picked ───────────────────
# The page grabs the frame shown when the video is paused and sends it as a
# JPEG; it is kept in POSTER_DIR under a random id, and the video's folder
# records which: {"posters": {"name.mp4": "<id>"}} in its rule file, so it
# travels with the folder, and a video moved or renamed on its own takes it
# along (moved_poster). Without one, the thumbnail is the video's first frame.
POSTER_DIR = API_DATA_DIR / "posters"
POSTER_MAX_BYTES = 8 * 1024 * 1024


def video_poster(area: str, rel: str) -> str | None:
    """The id of the frame picked for the video `rel`, if one was."""
    folder, name = os.path.split(rel)
    pid = ((_rule(area, folder) or {}).get("posters") or {}).get(name)
    return pid if isinstance(pid, str) and pid.isalnum() else None


def poster_path(pid: str) -> Path:
    return POSTER_DIR / f"{pid}.jpg"


def set_video_poster(area: str, rel: str, jpeg: bytes | None) -> str | None:
    """Make `jpeg` the thumbnail of the video `rel` (None: back to its first
    frame). Its new id."""
    folder, name = os.path.split(rel)
    old = video_poster(area, rel)
    pid = None
    if jpeg is not None:
        if len(jpeg) > POSTER_MAX_BYTES or not jpeg.startswith(b"\xff\xd8\xff"):
            raise AccessError("that is not a JPEG picture", 400)
        pid = secrets.token_hex(12)
        POSTER_DIR.mkdir(parents=True, exist_ok=True)
        poster_path(pid).write_bytes(jpeg)
        _change_record(area, folder, "posters", lambda r: r.__setitem__(name, pid))
    elif old is not None:
        _change_record(area, folder, "posters", lambda r: r.pop(name, None))
    if old is not None:
        poster_path(old).unlink(missing_ok=True)
    return pid


def moved_poster(area: str, old: str, to_area: str | None, new: str | None) -> None:
    """A video moved or renamed keeps its picked frame; deleted (no `new`),
    the frame goes with it."""
    pid = video_poster(area, old)
    if pid is None:
        return
    folder, name = os.path.split(old)
    _change_record(area, folder, "posters", lambda r: r.pop(name, None))
    if to_area is not None and new and shared(to_area):
        nfolder, nname = os.path.split(new)
        _change_record(to_area, nfolder, "posters", lambda r: r.__setitem__(nname, pid))
    else:
        poster_path(pid).unlink(missing_ok=True)


def can(user: str, area: str, path: str, need: str, *, cache: dict | None = None) -> bool:
    """Whether `user` has at least `need` on `path`: a folder is judged by
    its own rule, a file by its folder's."""
    if any(part in (".", "..") for part in path.split("/")):
        # `mine/../theirs` would be judged by `mine`, then opened as `theirs`.
        return False
    p = _dir(area, path)
    if area == PRIVATE:
        # The top only to look at (it lists their own folder); a file loose
        # at the top is nobody's; anything in their own folder is theirs.
        home = _home(path)
        if home is None:
            return _rank("see") >= _rank(need)
        return home == user and ("/" in path.strip("/") or p.is_dir())
    folder = path if (not path or p.is_dir()) else os.path.dirname(path)
    if cache is not None:
        if folder not in cache:
            cache[folder] = access(user, area, folder)
        a = cache[folder]
    else:
        a = access(user, area, folder)
    return _rank(a["level"]) >= _rank(need)


def require(user: str, area: str, path: str, need: str) -> None:
    if not can(user, area, path, need):
        what = {"see": "see", "add": "add to", "manage": "change"}[need]
        # "Not found" for what the user may not even see: a private folder's
        # name is not something to confirm to them.
        raise AccessError(f"not permitted to {what} that", 404 if need == "see" else 403)


def filter_listing(user: str, area: str, files: list[dict]) -> list[dict]:
    """A browse() listing of the library narrowed to what `user` may see,
    each folder carrying its `access` — the panel shows the lock and offers
    Sharing from it."""
    cache: dict[str, dict] = {}
    out = []
    for f in files:
        is_folder = f.get("kind") == "folder"
        folder = f["path"] if is_folder else f.get("folder", "")
        if not is_folder and not folder:
            continue  # loose at the top: nobody's
        if folder not in cache:
            cache[folder] = access(user, area, folder)
        a = cache[folder]
        if _rank(a["level"]) < _rank("see"):
            continue
        if f.get("kind") == "video":
            pid = video_poster(area, f["path"])
            if pid is not None:
                f = {**f, "poster": pid}
        if is_folder:
            f = {**f, "access": a}
            if area == VAULT_AREA and (_dir(area, f["path"]) / VAULT).is_file():
                f["vault"] = True
        out.append(f)
    # A folder's size and count are what this user sees of it: what is in a
    # folder hidden from them is not even counted.
    sizes: dict[str, int] = {}
    children: dict[str, int] = {}
    for f in out:
        parent = f["path"].rpartition("/")[0]
        children[parent] = children.get(parent, 0) + 1
        if f.get("kind") != "folder":
            walk = parent
            while walk:
                sizes[walk] = sizes.get(walk, 0) + (f.get("size") or 0)
                walk = walk.rpartition("/")[0]
    return [{**f, "size": sizes.get(f["path"], 0), "children": children.get(f["path"], 0)}
            if f.get("kind") == "folder" else f for f in out]


def rule_here(area: str, folder: str) -> dict:
    return dict(_rule(area, folder) or {})


def set_rule(user: str, area: str, folder: str, visibility: str | None, people: dict[str, str]) -> dict:
    """Change who may see `folder`: only its owner may. `visibility` None
    goes back to following the folder above."""
    if area == PRIVATE:
        raise AccessError("folders of Documents are private to their owner", 400)
    if not folder or not _dir(area, folder).is_dir():
        raise AccessError("that is not a folder of the library", 404)
    if not access(user, area, folder)["can_share"]:
        raise AccessError("only the folder's owner can change who sees it")
    if vault_of(area, folder) is not None:
        raise AccessError("an encrypted folder stays private", 400)
    if visibility is not None and visibility not in MODES:
        raise AccessError(f"visibility is one of {', '.join(MODES)}", 400)
    known = set(users())
    clean = {}
    for name, level in (people or {}).items():
        if name not in known:
            raise AccessError(f"no user called {name!r}", 400)
        if level not in ("see", "add", "manage"):
            raise AccessError("a person's access is see, add or manage", 400)
        clean[name] = level
    rule = rule_here(area, folder)
    rule.pop("visibility", None)
    rule.pop("people", None)
    if visibility is not None:
        rule["visibility"] = visibility
        if clean:
            rule["people"] = clean
    side = _dir(area, folder) / SIDE
    if rule:
        side.write_text(json.dumps(rule, indent=2), encoding="utf-8")
    elif side.exists():
        side.unlink()
    return access(user, area, folder)


def users(area: str | None = None) -> list[str]:
    """Everyone who can open the Media panel — who a folder can be shared
    with; with `area`, only those who may also see that library."""
    out = []
    for name in USERS:
        vis = visible_panels(name)
        if (vis is None or "media" in vis) and (area is None or may_see_media(name, area)):
            out.append(name)
    return sorted(out)


# ── vaults (encrypted folders of Documents) ────────────────────────────────
def vault_of(area: str, path: str) -> str | None:
    """The vault `path` is in or is -- its top folder, relative to the
    library -- or None."""
    if area != VAULT_AREA or not shared(area):
        return None
    parts = [p for p in path.split("/") if p]
    for i in range(len(parts) + 1):
        rel = "/".join(parts[:i])
        if (_dir(area, rel) / VAULT).is_file():
            return rel
    return None


def _check_vault_file(data) -> dict:
    """The vault file's shape (VAULT.md): nothing in it is secret, but it has
    to be something the browser and the app can unlock."""
    import base64

    def blob(v, n):
        try:
            return isinstance(v, str) and len(base64.b64decode(v, validate=True)) == n
        except ValueError:
            return False
    kdf = data.get("kdf") if isinstance(data, dict) else None
    ok = (isinstance(data, dict) and data.get("v") == 1 and isinstance(kdf, dict)
          and kdf.get("alg") == "argon2id"
          and isinstance(kdf.get("m"), int) and 8 <= kdf["m"] <= 1 << 20
          and isinstance(kdf.get("t"), int) and 1 <= kdf["t"] <= 10
          and isinstance(kdf.get("p"), int) and 1 <= kdf["p"] <= 8
          and all(isinstance(data.get(w), dict) and blob(data[w].get("salt"), 16)
                  and blob(data[w].get("nonce"), 12) and blob(data[w].get("key"), 48)
                  for w in ("password", "recovery")))
    if not ok:
        raise AccessError("not a vault file this server understands", 400)
    return {"v": 1, "kdf": {k: kdf[k] for k in ("alg", "m", "t", "p")},
            **{w: {k: data[w][k] for k in ("salt", "nonce", "key")} for w in ("password", "recovery")}}


def make_vault(user: str, area: str, folder: str, data) -> dict:
    """`folder` (just made by `user`) becomes a vault: theirs, private, with
    its vault file."""
    clean = _check_vault_file(data)
    d = _dir(area, folder)
    (d / SIDE).write_text(json.dumps({"visibility": "private"}, indent=2), encoding="utf-8")
    (d / VAULT).write_text(json.dumps(clean, indent=2), encoding="utf-8")
    return access(user, area, folder)


def read_vault(area: str, folder: str) -> dict:
    try:
        return json.loads((_dir(area, folder) / VAULT).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise AccessError("that is not an encrypted folder", 404)


def replace_vault(user: str, area: str, folder: str, data) -> None:
    """A new vault file -- a changed password -- from the vault's owner."""
    if vault_of(area, folder) != folder:
        raise AccessError("that is not an encrypted folder", 404)
    owner = _home(folder) == user if area == PRIVATE else access(user, area, folder)["can_share"]
    if not owner:
        raise AccessError("only the folder's owner can change its password")
    clean = _check_vault_file(data)
    tmp = _dir(area, folder) / (VAULT + ".tmp")
    tmp.write_text(json.dumps(clean, indent=2), encoding="utf-8")
    tmp.replace(_dir(area, folder) / VAULT)
