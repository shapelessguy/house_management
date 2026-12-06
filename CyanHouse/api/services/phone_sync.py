"""When a user's Documents last changed, for the phone app's folder sync
(android_wrapper Sync.kt; api/routers/phone_sync.py for its rules).

The phone does not ask on its own: the stamp is the "documents" counter of
GET /api/version (api/routers/phone_sync.py `versions`), the held request
its watcher keeps open anyway, and the phone syncs when it moves. It moves
when anything in the user's folder changes (inotify, fs_watch) and when
their keep-on-phone rules do. It is a time, not kept: after a restart every
phone syncs once.
"""
import threading
import time

from api.auth import USERS
from api.config import DOCUMENTS_DIR

_stamps: dict[str, int] = {}
_followed: set[str] = set()
_lock = threading.Lock()


def bump(user: str) -> None:
    _stamps[user] = time.time_ns() // 1_000_000


def stamp(user: str) -> int:
    """The user's stamp (milliseconds); their folder is followed from the
    first ask on. Asked on every API answer (its X-*-Version headers): a
    dict lookup once followed."""
    _follow(user)
    return _stamps.setdefault(user, time.time_ns() // 1_000_000)


def _follow(user: str) -> None:
    if DOCUMENTS_DIR is None or user not in USERS:
        return
    with _lock:
        if user in _followed:
            return
        _followed.add(user)
    from api.services import fs_watch
    # It waits for the folder if it is not there (yet, or the drive is out).
    fs_watch.follow(DOCUMENTS_DIR / user, lambda: bump(user))
