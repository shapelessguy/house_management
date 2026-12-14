"""Auth: a username + token pair, accepted either as a `diary_auth` cookie
holding `base64(user:token)` or as HTTP Basic (`Authorization: Basic
base64(user:token)`). The browser SPA manages the cookie and it takes
precedence; Android sends the Basic header (it has no cookie).

Users come from, in order:
  1. env var  DIARY_USERS='{"alice":{"token":"tok1","permissions":{}}}'
  2. users.json (git-ignored; top level, or wherever config.json's
     USERS_FILE says) -- see users.json.example. Read again whenever it
     changes (watch_users): a user added, removed or given other
     permissions counts within a couple of seconds, no restart needed.
  3. dev fallback  {"dev": {"token": "dev", "permissions": {}}}  (logs a warning)

Each user is `{"token": str, "permissions": dict}`:
  * `permissions.visibility`, an optional list of the tabs a user is
    restricted to: the ids in TABS below, one per tab inside a panel
    ("weather_forecast", "finance", "calendar", ...), or the panel's own id
    for a panel without tabs ("controls", "food"). A panel shows when any of
    its tabs does. Omitted entirely, a user sees/can call everything -- an
    allowlist that only narrows things down when explicitly set. Each router
    module's `PANEL` names the tab(s) whose data it serves. The Media panel
    is not listed here: it is visible exactly when the user may see at least
    one of its folders (below), and its tabs follow those folders.
  * The Media panel's folders, each its own permission (no list of them):
      - `movies`, `music`: true gives the film and the music library.
      - `image_allocation`, `doc_allocation`: the space in Images and in
        Documents a user is given, in GB (a number; 0, omitted or not a
        number: no access at all). Documents above 0 also gives the user's
        own folder as a WebDAV drive (services/earth_dav.py, the phone's
        folder sync) and the phone's Send to. (What may be put there is not
        yet held to them.)
      - `plex_libraries`: true gives the staging areas that are only a
        library -- no inbox, nothing processed into them ("TV Series",
        "Movies-GER"): PLEX_LIBRARIES.
      - `media_editor`: true gives the processing: the staging areas with
        an inbox ("Downloads", "Audio") and their outputs, "Extract tracks"'s
        folder (EXTRACT_TO), and the Torrents and Downloads tabs (qBittorrent
        and pyLoad). Not the Plex libraries: those only `plex_libraries` gives.
  * other names, opt-in flags, off unless set true: `publish` (move things
    between the Media panel's folders). Albums and Documents folders (folder_access.py) and
    calendars (services/calendar.py) answer to their owners and whoever they
    were shared with, never to a flag. `apartment_manager`: makes and changes
    the Apartment tab's apartments (services/apartment.py); being put in one
    gives a user that tab, listed or not.

A user may also give themselves a password, from the account menu of either
app (PUT /api/password, signed in with the token). It lives hashed in
passwords.json beside diary.db (API_DATA_DIR), never in users.json, and Lansi
reads it too to let them in. It is only ever exchanged for
the token (token_for_password, POST /api/token and /api/login), which the
client then uses as always.
"""
import base64
import json
import os
import secrets
import threading
import time
from collections import defaultdict, deque
from urllib.parse import unquote

from fastapi import Depends, HTTPException, Request, status
from fastapi.requests import HTTPConnection

from api.config import API_DATA_DIR, EXTRACT_TO, MOVIES_KEY, STAGING, USERS_DATA, USERS_PATH
from api.passwords import hash_password, password_matches, password_problem


def _load_users() -> dict[str, dict]:
    raw = os.environ.get("DIARY_USERS")
    if raw:
        return {str(k): dict(v) for k, v in json.loads(raw).items()}

    if USERS_DATA:
        return {str(k): dict(v) for k, v in USERS_DATA.items()}

    print("WARNING: no DIARY_USERS / users.json -- using dev/dev credentials")
    return {"dev": {"token": "dev", "permissions": {}}}


USERS = _load_users()


# ── users.json, read again when it changes ─────────────────────────────────
# USERS is updated in place, never replaced: every module that imported it
# holds this same dict. A file that doesn't parse (saved half-way, a typo)
# changes nothing; the next good save is taken.
USERS_CHECK_SECONDS = 2


def _users_stamp() -> tuple[int, int] | None:
    try:
        st = USERS_PATH.stat()
        return st.st_mtime_ns, st.st_size
    except OSError:
        return None


_users_seen = _users_stamp()
# Moves on every users.json taken: what a user may see can have changed, so
# the Media panel's version (routers/prep.py) moves with it and open pages
# fetch their tabs again.
users_generation = 0


def reload_users() -> bool:
    """Take users.json again if it changed since last read. True if it did."""
    global _users_seen, users_generation
    stamp = _users_stamp()
    if stamp is None or stamp == _users_seen:
        return False
    _users_seen = stamp
    try:
        data = json.loads(USERS_PATH.read_text("utf-8"))
        # Only a whole, valid file is taken: an object of users, each an
        # object with a token, and permissions (if any) an object too.
        if not isinstance(data, dict) or not data:
            raise ValueError("it should be an object of users")
        for name, entry in data.items():
            if not isinstance(entry, dict):
                raise ValueError(f"{name}: not an object")
            if not isinstance(entry.get("token"), str) or not entry["token"]:
                raise ValueError(f"{name}: no token")
            if not isinstance(entry.get("permissions", {}), dict):
                raise ValueError(f"{name}: permissions should be an object")
        fresh = {str(k): dict(v) for k, v in data.items()}
    except Exception as e:
        print(f"WARNING: users.json not taken, keeping the users as they were: {e}")
        return False
    added = set(fresh) - set(USERS)
    removed = set(USERS) - set(fresh)
    USERS.clear()
    USERS.update(fresh)
    users_generation += 1
    print(f"users.json read again: {len(fresh)} users"
          + (f", added {sorted(added)}" if added else "")
          + (f", removed {sorted(removed)}" if removed else ""))
    if added:
        # A new user's diary starts as everyone's does (api/db.py).
        from api.db import _seed_all_users, connect  # db imports this module
        with connect() as conn:
            _seed_all_users(conn)
    return True


def watch_users() -> None:
    """Keeps USERS in step with users.json, in a thread of its own -- not
    when the users come from DIARY_USERS (or the dev fallback)."""
    if os.environ.get("DIARY_USERS") or not USERS_DATA:
        return

    def loop():
        while True:
            time.sleep(USERS_CHECK_SECONDS)
            try:
                reload_users()
            except Exception as e:
                print(f"WARNING: reading users.json again failed: {e}")

    threading.Thread(target=loop, name="users-json", daemon=True).start()


def _split(b64: str) -> tuple[str, str] | None:
    try:
        user, _, token = base64.b64decode(b64).decode("utf-8").partition(":")
        return user, token
    except Exception:
        return None


def require_user(request: HTTPConnection) -> str:
    # HTTPConnection rather than Request, so WebSocket routes sign in the same way.
    # Cookie first: it is what the SPA explicitly manages on login/logout. The
    # browser may keep auto-sending a stale `Authorization: Basic` header it
    # cached from an earlier 401 dialog — that must not override the cookie.
    creds: tuple[str, str] | None = None

    cookie = request.cookies.get("diary_auth")
    if cookie:
        creds = _split(cookie)

    if creds is None:
        header = request.headers.get("authorization", "")
        if header[:6].lower() == "basic ":
            creds = _split(header[6:].strip())

    if creds is not None:
        user, token = creds
        expected = USERS.get(user)
        expected_token = expected.get("token") if expected else None
        if expected_token is not None and secrets.compare_digest(
            expected_token.encode("utf-8"), token.encode("utf-8")
        ):
            # Stash it so middleware (which runs after the route) can read the
            # authenticated user without re-parsing the credential.
            request.state.username = user
            return user

    # NOTE: deliberately no `WWW-Authenticate: Basic` header — it makes the
    # browser pop its native sign-in dialog and then cache those credentials
    # for the whole origin, which then shadow the SPA's cookie. The SPA has its
    # own login screen; Android sends the Basic header proactively.
    raise HTTPException(status.HTTP_401_UNAUTHORIZED, "bad username or token")


# ── passwords ──────────────────────────────────────────────────────────────
# {"<user>": "<hash>"}, written only through set_password. Hashing and the
# strength rule are in api/passwords.py.
PASSWORDS_PATH = API_DATA_DIR / "passwords.json"
_passwords_lock = threading.Lock()


def _read_passwords() -> dict[str, str]:
    try:
        return json.loads(PASSWORDS_PATH.read_text("utf-8"))
    except FileNotFoundError:
        return {}


def has_password(user: str) -> bool:
    return user in _read_passwords()


def set_password(user: str, password: str | None) -> None:
    """Sets `user`'s password, or removes it (None). 400s a weak one."""
    if password is not None and (problem := password_problem(password)):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"the password needs {problem}")
    with _passwords_lock:
        stored = _read_passwords()
        if password is None:
            stored.pop(user, None)
        else:
            stored[user] = hash_password(password)
        tmp = PASSWORDS_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(stored, indent=2), "utf-8")
        tmp.chmod(0o600)
        tmp.replace(PASSWORDS_PATH)


# A password is weaker than a token, so wrong guesses are rationed per user:
# MAX_FAILURES within FAILURE_WINDOW seconds, then 429 until the oldest ages
# out. Only the password route is locked; the token keeps working.
MAX_FAILURES, FAILURE_WINDOW = 5, 15 * 60
_failures: dict[str, deque[float]] = defaultdict(deque)
_failures_lock = threading.Lock()


def token_for_password(user: str, password: str) -> str:
    """`user`'s token, for the right password: 401 otherwise (also for a
    user with no password set), 429 after too many wrong ones."""
    now = time.monotonic()
    with _failures_lock:
        recent = _failures[user]
        while recent and now - recent[0] > FAILURE_WINDOW:
            recent.popleft()
        if len(recent) >= MAX_FAILURES:
            raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS,
                                "too many wrong passwords, try again later")
    stored = _read_passwords().get(user)
    token = (USERS.get(user) or {}).get("token")
    if stored and token and password_matches(stored, password):
        return token
    with _failures_lock:
        _failures[user].append(time.monotonic())
    raise HTTPException(status.HTTP_401_UNAUTHORIZED, "bad username or password")


def basic_header(user: str) -> dict[str, str]:
    """`user`'s own credential as an Authorization header, for services on
    the LAN that sign people in with their CyanHouse users too (CyanManager's
    fn service, see api/routers/controls.py)."""
    token = (USERS.get(user) or {}).get("token")
    if not token:
        return {}
    cred = base64.b64encode(f"{user}:{token}".encode("utf-8")).decode("ascii")
    return {"Authorization": f"Basic {cred}"}


# Each panel's tabs, by the ids `visibility` lists. A panel without tabs is
# its own single tab. The web UI keeps the same ids (App.tsx and the panels).
TABS: dict[str, tuple[str, ...]] = {
    "controls": ("controls",),
    "environment": ("weather_overview", "weather_forecast", "historical_weather", "stocks_charts"),
    "personal": ("tables", "finance", "api_balances"),
    "food": ("food",),
    "home": ("calendar", "apartment"),
}


def visible_panels(user: str) -> set[str] | None:
    """`None` means unrestricted (every panel and tab) -- a user with no
    `visibility` entry in their permissions. Otherwise the tabs the list
    allows, together with the panels holding at least one of them, plus the
    Media panel when they may see any of its folders: "media" (or "movies",
    its old name) in the list itself counts for nothing. Panel and tab ids
    never clash, so one set holds both."""
    perms = (USERS.get(user) or {}).get("permissions") or {}
    vis = perms.get("visibility")
    if vis is None:
        return None
    known = {t for tabs in TABS.values() for t in tabs}
    out = {t for t in vis if t in known}
    if "apartment" not in out:
        # In an apartment: its tab, whatever the list says (a manager invites
        # any user -- api/services/apartment.py).
        from api.services import apartment  # it imports this module
        if user in apartment.member_users():
            out.add("apartment")
    out |= {panel for panel, tabs in TABS.items() if out.intersection(tabs)}
    if _has_media(user):
        out.add("media")
    return out


def has_permission(user: str, name: str) -> bool:
    """A named, opt-in permission from `permissions.<name>`.

    Unlike `visibility`, which narrows a default of "everything", these
    default to **off**: publishing moves files into the real library, so it
    is granted deliberately or not at all."""
    perms = (USERS.get(user) or {}).get("permissions") or {}
    return bool(perms.get(name))


def granted(user: str) -> dict[str, bool]:
    """The opt-in permissions this user holds, for /api/me — so a client can
    hide an action it isn't allowed to take rather than discovering it from
    a 403. The spaces in GB are not flags; what the folder permissions give
    shows up as the folders /api/prep/areas lists and the `downloaders` flag."""
    perms = (USERS.get(user) or {}).get("permissions") or {}
    out = {k: bool(v) for k, v in perms.items() if k not in ("visibility", "media", IMAGE_ALLOCATION, DOC_ALLOCATION)}
    out["downloaders"] = may_use_downloaders(user)
    # Whether the user has Images and Documents at all (space above 0): the
    # phone's Send to and folder sync leave out what they don't have.
    out["images"] = image_allocation(user) > 0
    out["documents"] = doc_allocation(user) > 0
    return out


# ── the Media panel's folders ──────────────────────────────────────────────
# Area keys as the panel and movie_prep use them: ":movies" the films, ":music",
# ":images", ":documents"; a staging area by its name, its output as "<name>:library".
LIBRARIES = {MOVIES_KEY: "Movies", ":music": "Music", ":images": "Images", ":documents": "Documents"}
MOVIES, MUSIC, PLEX, MEDIA_EDITOR = "movies", "music", "plex_libraries", "media_editor"
IMAGE_ALLOCATION, DOC_ALLOCATION = "image_allocation", "doc_allocation"
# Library -> the flag or the space (GB) that gives it.
_LIBRARY_FLAG = {MOVIES_KEY: MOVIES, ":music": MUSIC}
_LIBRARY_SPACE = {":images": IMAGE_ALLOCATION, ":documents": DOC_ALLOCATION}
# The staging areas that are only a library: no inbox (nothing lands there to
# be processed) and not where "Extract tracks" puts what it pulls out.
PLEX_LIBRARIES = {n for n, c in STAGING.items() if not c.get("inbox") and n != EXTRACT_TO}


def _allocation(user: str, key: str) -> float:
    perms = (USERS.get(user) or {}).get("permissions") or {}
    v = perms.get(key)
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return 0.0
    return float(v) if v > 0 else 0.0


def doc_allocation(user: str) -> float:
    """The user's space in Documents, in GB (0: no Documents)."""
    return _allocation(user, DOC_ALLOCATION)


def image_allocation(user: str) -> float:
    """The user's space in Images, in GB (0: no Images)."""
    return _allocation(user, IMAGE_ALLOCATION)


def _has_media(user: str) -> bool:
    """Whether the user may see at least one of the Media panel's folders."""
    return any(has_permission(user, f) for f in (MOVIES, MUSIC, PLEX, MEDIA_EDITOR)) \
        or any(_allocation(user, k) > 0 for k in _LIBRARY_SPACE.values())


def may_see_media(user: str, area: str) -> bool:
    """Whether `area` (a folder of the Media panel, either half of a staging
    pair) is one this user may see."""
    name = (area or "").removesuffix(":library")
    if name in _LIBRARY_FLAG:
        return has_permission(user, _LIBRARY_FLAG[name])
    if name in _LIBRARY_SPACE:
        return _allocation(user, _LIBRARY_SPACE[name]) > 0
    if name in PLEX_LIBRARIES:
        return has_permission(user, PLEX)
    return has_permission(user, MEDIA_EDITOR)


def may_use_downloaders(user: str) -> bool:
    return has_permission(user, MEDIA_EDITOR)


def require_media_area(request: Request, user: str = Depends(require_user)) -> str:
    """Router dependency for everything that takes a Media folder: 403s a
    request naming one the user may not see -- as `area` or `to_area`, or
    inside a film id (`@<area>/...`, api/services/movies.py) -- so a folder
    left out of someone's list cannot be reached by URL either, not just
    missing from their tabs. Endpoints that take the area another way (an
    upload's metadata) check with may_see_media themselves."""
    q = request.query_params
    named = [q.get("area"), q.get("to_area")]
    if "id" in q:
        # A film id: `@<area>/...` outside the film library, bare inside it.
        movie_id = unquote(q.get("id") or "")
        named.append(movie_id[1:].partition("/")[0] if movie_id.startswith("@") else MOVIES_KEY)
    for area in named:
        if area is not None and not may_see_media(user, area):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "not permitted to see that folder")
    if "id" in q:
        # A video in Images or Documents (`@<area>/<path>`) is also judged by
        # its folder: in Documents, nobody plays what is in another's folder.
        from api.services import folder_access  # it imports this module
        movie_id = unquote(q.get("id") or "")
        area, _, rel = movie_id[1:].partition("/") if movie_id.startswith("@") else ("", "", "")
        if folder_access.shared(area) and (
                any(p in folder_access.PROTECTED for p in rel.split("/"))
                or not folder_access.can(user, area, rel.strip("/"), "see")):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "no such movie")
    return user


def require_library(area: str):
    """Dependency factory for an endpoint that serves one library as a whole
    (the film list, the music library) and so names no area of its own."""
    def _dep(user: str = Depends(require_user)) -> str:
        if not may_see_media(user, area):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "not permitted to see that folder")
        return user
    return _dep


def require_downloaders(user: str = Depends(require_user)) -> str:
    """Router dependency for qBittorrent and pyLoad (the Torrents and
    Downloads tabs)."""
    if not may_use_downloaders(user):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "not permitted to use the downloaders")
    return user


def require_permission(name: str):
    """Dependency factory: 403s a user without the named permission."""
    def _dep(user: str = Depends(require_user)) -> str:
        if not has_permission(user, name):
            raise HTTPException(
                status.HTTP_403_FORBIDDEN, f"not permitted to {name}")
        return user
    return _dep


def require_panel(panel: str | tuple[str, ...]):
    """Dependency factory for `app.include_router(..., dependencies=[...])`:
    401s an unauthenticated caller (via the nested require_user) same as
    always, and additionally 403s an authenticated one whose visibility
    doesn't include `panel` -- a panel or tab id, or a tuple of them, any one
    of which will do (a router several tabs read from) -- so a restricted
    user can't reach this router's endpoints directly even knowing the URL,
    not just fail to see the tab for it."""
    wanted = (panel,) if isinstance(panel, str) else tuple(panel)
    def _dep(user: str = Depends(require_user)) -> str:
        vis = visible_panels(user)
        if vis is not None and not vis.intersection(wanted):
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"not permitted to access {'/'.join(wanted)!r}")
        return user
    return _dep

