"""Who may sign in, with which token, and what each may see and do: users.db
(USERS_DB), managed from the admin page in Settings (api/routers/admin.py).

  users             name, token (as it is: the admin page shows it), the
                    hashed password a user may set themselves (api/passwords.py),
                    admin (may use the admin page), created_at, avatar (the
                    picture in the bar, set by the user or an admin; NULL:
                    their initials) and avatar_at (when, for its URL)
  user_permissions  one row per user and permission that is on: the matrix
                    of users × PERMISSIONS. value is 1 for a flag, the GB for
                    a space; no row = off (or 0 GB).

Every permission defaults to off, the tabs too: a user sees the tabs whose
row they have. Other programs read this file directly, read-only: Lansi
and Bullet (the token, the password and their `Lansi` or `Bullet` flag) and
the chatmock container (the tokens of the users it serves).

The first start with no users fills it from users.json and passwords.json,
which are then renamed *.migrated: `visibility`'s tabs become rows of their
own (no `visibility` at all: every tab), and whoever saw every tab becomes
an admin.
"""
from __future__ import annotations

import json
import re
import secrets
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from fastapi import HTTPException, status

from api.config import API_DATA_DIR, USERS_DB, USERS_PATH

PASSWORDS_JSON = API_DATA_DIR / "passwords.json"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    name       TEXT PRIMARY KEY,
    token      TEXT NOT NULL UNIQUE,
    password   TEXT,                       -- api/passwords.py's hash; NULL: none set
    admin      INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    avatar     BLOB,                       -- a small PNG/JPEG/WebP; NULL: the initials
    avatar_at  TEXT
);
CREATE TABLE IF NOT EXISTS user_permissions (
    user  TEXT NOT NULL REFERENCES users(name) ON DELETE CASCADE,
    name  TEXT NOT NULL,
    value REAL NOT NULL,                   -- 1: a flag that is on; a space: its GB
    PRIMARY KEY (user, name)
);
"""

# Each panel's tabs, by their permission names. A panel without tabs is its
# own single tab. The web UI keeps the same ids (App.tsx and the panels).
TABS: dict[str, tuple[str, ...]] = {
    "controls": ("controls",),
    "environment": ("weather_overview", "weather_forecast", "historical_weather", "stocks_charts"),
    "personal": ("tables", "finance", "api_balances"),
    "food": ("food",),
    "home": ("calendar", "apartment"),
}
FLAG, GB = "flag", "gb"
# What the admin page offers, by panel: (name, kind). A tab is a flag too.
PERMISSIONS: list[tuple[str, list[tuple[str, str]]]] = [
    ("controls", [("controls", FLAG)]),
    ("environment", [(t, FLAG) for t in TABS["environment"]]),
    ("personal", [(t, FLAG) for t in TABS["personal"]]),
    ("food", [("food", FLAG)]),
    ("home", [("calendar", FLAG), ("apartment", FLAG), ("apartment_manager", FLAG)]),
    ("media", [("movies", FLAG), ("music", FLAG), ("plex_libraries", FLAG), ("media_editor", FLAG),
               ("publish", FLAG), ("image_allocation", GB), ("doc_allocation", GB)]),
    ("other", [("system_stats", FLAG), ("Lansi", FLAG), ("Bullet", FLAG)]),
]
KINDS = {name: kind for _, perms in PERMISSIONS for name, kind in perms}
MAX_GB = 100_000
# A name is also a folder name here and in Lansi.
_NAME = re.compile(r"[a-z0-9_]{1,40}")
WORDS = Path("/usr/share/dict/american-english")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@contextmanager
def connect():
    conn = sqlite3.connect(USERS_DB, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    USERS_DB.parent.mkdir(parents=True, exist_ok=True)
    with connect() as conn:
        conn.executescript(_SCHEMA)
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(users)")}
        for col, kind in (("avatar", "BLOB"), ("avatar_at", "TEXT")):
            if col not in cols:  # a users.db from before the pictures
                conn.execute(f"ALTER TABLE users ADD COLUMN {col} {kind}")
        if conn.execute("SELECT 1 FROM users LIMIT 1").fetchone() is None:
            _migrate(conn)
    USERS_DB.chmod(0o600)


def _migrate(conn: sqlite3.Connection) -> None:
    """users.json and passwords.json into the tables, once."""
    try:
        users = json.loads(USERS_PATH.read_text("utf-8"))
    except (OSError, ValueError):
        print(f"WARNING: no users in {USERS_DB} and no {USERS_PATH} to take them from")
        return
    try:
        passwords = json.loads(PASSWORDS_JSON.read_text("utf-8"))
    except (OSError, ValueError):
        passwords = {}
    every_tab = {t for tabs in TABS.values() for t in tabs}
    now = _now()
    for name, entry in users.items():
        perms = dict(entry.get("permissions") or {})
        vis = perms.pop("visibility", None)
        perms.pop("media", None)  # the Media panel's old id: it follows its folders
        tabs = every_tab if vis is None else {t for t in vis if t in every_tab}
        rows = {t: 1.0 for t in tabs}
        for k, v in perms.items():
            if isinstance(v, bool):
                if v:
                    rows[k] = 1.0
            elif isinstance(v, (int, float)) and v > 0:
                rows[k] = float(v)
        conn.execute("INSERT INTO users(name, token, password, admin, created_at) VALUES (?, ?, ?, ?, ?)",
                     (name, entry["token"], passwords.get(name), int(tabs == every_tab), now))
        conn.executemany("INSERT INTO user_permissions(user, name, value) VALUES (?, ?, ?)",
                         [(name, k, v) for k, v in rows.items()])
    conn.commit()
    for path in (USERS_PATH, PASSWORDS_JSON):
        if path.exists():
            path.rename(path.with_name(path.name + ".migrated"))
    admins = [r[0] for r in conn.execute("SELECT name FROM users WHERE admin = 1")]
    print(f"users.db: {len(users)} users taken from {USERS_PATH.name}; admins {admins}")


def load() -> dict[str, dict]:
    """Every user as api/auth.py keeps them: {name: {token, password, admin,
    permissions: {name: True | GB}}}."""
    with connect() as conn:
        out = {r["name"]: {"token": r["token"], "password": r["password"], "admin": bool(r["admin"]),
                           "created_at": r["created_at"], "avatar_at": r["avatar_at"], "permissions": {}}
               # Not the pictures themselves: avatar() reads one when asked.
               for r in conn.execute("SELECT name, token, password, admin, created_at, avatar_at "
                                     "FROM users ORDER BY name")}
        for r in conn.execute("SELECT * FROM user_permissions"):
            if r["user"] in out:
                out[r["user"]]["permissions"][r["name"]] = r["value"] if KINDS.get(r["name"]) == GB else bool(r["value"])
    return out


def new_token() -> str:
    """Ten random words, dash-joined (a long random string without a word list)."""
    try:
        words = [w for w in (line.strip() for line in WORDS.read_text("utf-8").splitlines())
                 if 3 <= len(w) <= 8 and w.isascii() and w.isalpha() and w.islower()]
    except OSError:
        words = []
    if len(words) < 1000:
        return secrets.token_urlsafe(32)
    return "-".join(secrets.choice(words) for _ in range(10))


def _bad(why: str) -> HTTPException:
    return HTTPException(status.HTTP_400_BAD_REQUEST, why)


def _user(conn: sqlite3.Connection, name: str) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM users WHERE name = ?", (name,)).fetchone()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such user")
    return row


def add_user(name: str) -> str:
    name = name.strip()
    if not _NAME.fullmatch(name):
        raise _bad("a name is 1 to 40 of a-z, 0-9 and _")
    with connect() as conn:
        if conn.execute("SELECT 1 FROM users WHERE name = ?", (name,)).fetchone():
            raise HTTPException(status.HTTP_409_CONFLICT, "there is already such a user")
        conn.execute("INSERT INTO users(name, token, admin, created_at) VALUES (?, ?, 0, ?)",
                     (name, new_token(), _now()))
    return name


def remove_user(by: str, name: str) -> None:
    if name == by:
        raise _bad("you can't remove yourself")
    with connect() as conn:
        _user(conn, name)
        conn.execute("DELETE FROM users WHERE name = ?", (name,))


def renew_token(name: str) -> None:
    with connect() as conn:
        _user(conn, name)
        conn.execute("UPDATE users SET token = ? WHERE name = ?", (new_token(), name))


def _value(perm: str, value: object) -> float:
    """A permission's row value: a flag on (True) or off (False), or a space
    in GB (0: none). 400s anything else."""
    kind = KINDS.get(perm)
    if kind is None:
        raise _bad(f"no such permission: {perm}")
    if kind == FLAG:
        if not isinstance(value, bool):
            raise _bad(f"{perm} is on or off")
        return 1.0 if value else 0.0
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= MAX_GB:
        raise _bad(f"{perm} is 0 to {MAX_GB} GB")
    return float(value)


def apply(by: str, permissions: list[tuple[str, str, object]], admins: list[tuple[str, bool]]) -> None:
    """The admin page's changes, saved together or not at all: (user,
    permission, value) and (user, admin). `by` may not take away their own
    admin."""
    rows = [(user, perm, _value(perm, value)) for user, perm, value in permissions]
    if any(user == by and not admin for user, admin in admins):
        raise _bad("you can't take away your own admin")
    with connect() as conn:
        for user in {u for u, _, _ in rows} | {u for u, _ in admins}:
            _user(conn, user)
        for user, perm, v in rows:
            if v:
                conn.execute("INSERT INTO user_permissions(user, name, value) VALUES (?, ?, ?) "
                             "ON CONFLICT(user, name) DO UPDATE SET value = excluded.value", (user, perm, v))
            else:
                conn.execute("DELETE FROM user_permissions WHERE user = ? AND name = ?", (user, perm))
        for user, admin in admins:
            conn.execute("UPDATE users SET admin = ? WHERE name = ?", (int(admin), user))


def set_password_hash(name: str, hashed: str | None) -> None:
    with connect() as conn:
        _user(conn, name)
        conn.execute("UPDATE users SET password = ? WHERE name = ?", (hashed, name))


# A picture: at most this big, and one of these (by its first bytes). The
# page sends it already cut to a small square (Avatar.tsx).
AVATAR_MAX = 512 * 1024
_IMAGE_TYPES = ((b"\x89PNG\r\n\x1a\n", "image/png"), (b"\xff\xd8\xff", "image/jpeg"))


def image_type(data: bytes) -> str | None:
    for magic, mime in _IMAGE_TYPES:
        if data.startswith(magic):
            return mime
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def set_avatar(name: str, data: bytes | None) -> None:
    """A user's picture, or (None) back to their initials."""
    if data is not None:
        if len(data) > AVATAR_MAX:
            raise _bad("the picture is too big")
        if image_type(data) is None:
            raise _bad("a picture is a PNG, JPEG or WebP")
    with connect() as conn:
        _user(conn, name)
        conn.execute("UPDATE users SET avatar = ?, avatar_at = ? WHERE name = ?",
                     (data, _now() if data is not None else None, name))


def avatar_url(name: str, at: str | None) -> str | None:
    """Where a page gets the picture: changes with it, so it can be kept."""
    return f"/api/avatar/{name}?v={re.sub(r'\D', '', at)}" if at else None


def avatar(name: str) -> bytes | None:
    with connect() as conn:
        row = conn.execute("SELECT avatar FROM users WHERE name = ?", (name,)).fetchone()
    return row["avatar"] if row else None
