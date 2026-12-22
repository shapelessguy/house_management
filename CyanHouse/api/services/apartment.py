"""Apartment — Home's Apartment tab. Everything in it belongs to an
apartment: a group of CyanHouse users, an independent block where the
apartment's things happen. Own DB (apartment.db), as calendar.py.

Apartments are made and changed by users with the `apartment_manager`
permission (Settings → Users). A manager
reaches the apartments they made or are a member of; anyone else only those
they are a member of, and may not change them.

Notifications: short messages for an apartment's people (or, with no
apartment, for everyone with the tab), which the phone app shows as a
notification (and nothing more) the moment one is added. They reach the
phone through the request it already keeps open, GET /api/version: its
"apartment" counter is the newest notification's id, and the phone fetches
those after the last one it showed (android_wrapper's AlarmService.kt); the
fetch hands each user only their apartments' ones.
"""
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone

from fastapi import HTTPException, status

from api.config import APARTMENT_DB
from api.db import bump, connect as _connect, get_version

_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS apartments (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL,
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS apartment_members (
    apartment_id INTEGER NOT NULL REFERENCES apartments(id) ON DELETE CASCADE,
    user         TEXT NOT NULL,
    PRIMARY KEY (apartment_id, user)
);
CREATE TABLE IF NOT EXISTS apartment_tasks (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    apartment_id INTEGER NOT NULL REFERENCES apartments(id) ON DELETE CASCADE,
    parent_id    INTEGER REFERENCES apartment_tasks(id) ON DELETE CASCADE,
    name         TEXT NOT NULL,
    icon         TEXT NOT NULL DEFAULT '',
    sort         INTEGER NOT NULL DEFAULT 0
    -- repeat, repeat_every, repeat_day, start_date, description: _TASK_COLUMNS
);
CREATE INDEX IF NOT EXISTS apartment_tasks_by_apartment ON apartment_tasks(apartment_id, parent_id, sort);
CREATE TABLE IF NOT EXISTS apartment_effort_votes (
    task_id INTEGER NOT NULL REFERENCES apartment_tasks(id) ON DELETE CASCADE,
    user    TEXT NOT NULL,
    effort  INTEGER NOT NULL,
    PRIMARY KEY (task_id, user)
);
CREATE TABLE IF NOT EXISTS apartment_claims (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    apartment_id INTEGER NOT NULL REFERENCES apartments(id) ON DELETE CASCADE,
    task_id      INTEGER REFERENCES apartment_tasks(id) ON DELETE SET NULL,
    task_name    TEXT NOT NULL,
    task_icon    TEXT NOT NULL DEFAULT '',
    user         TEXT NOT NULL,
    claimed_at   TEXT NOT NULL,
    effort       INTEGER NOT NULL DEFAULT 0,
    due_before   TEXT
);
CREATE INDEX IF NOT EXISTS apartment_claims_by_apartment ON apartment_claims(apartment_id, id);
CREATE TABLE IF NOT EXISTS apartment_claim_downs (
    claim_id INTEGER NOT NULL REFERENCES apartment_claims(id) ON DELETE CASCADE,
    user     TEXT NOT NULL,
    PRIMARY KEY (claim_id, user)
);
CREATE TABLE IF NOT EXISTS apartment_notifications (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    author     TEXT NOT NULL,
    title      TEXT NOT NULL,
    body       TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS apartment_shopping (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    apartment_id INTEGER NOT NULL REFERENCES apartments(id) ON DELETE CASCADE,
    name         TEXT NOT NULL,
    added_by     TEXT NOT NULL,
    added_at     TEXT NOT NULL,
    bought_by    TEXT,
    bought_at    TEXT
);
CREATE INDEX IF NOT EXISTS apartment_shopping_by_apartment ON apartment_shopping(apartment_id, id);
CREATE TABLE IF NOT EXISTS apartment_expenses (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    apartment_id INTEGER NOT NULL REFERENCES apartments(id) ON DELETE CASCADE,
    user         TEXT NOT NULL,            -- who paid
    day          TEXT NOT NULL,            -- YYYY-MM-DD
    total_cents  INTEGER NOT NULL,
    itemized     INTEGER NOT NULL,         -- 1: each item has its price; 0: one total
    created_by   TEXT NOT NULL,
    created_at   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS apartment_expenses_by_apartment ON apartment_expenses(apartment_id, day, id);
CREATE TABLE IF NOT EXISTS apartment_expense_items (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    expense_id  INTEGER NOT NULL REFERENCES apartment_expenses(id) ON DELETE CASCADE,
    name        TEXT NOT NULL,
    price_cents INTEGER,                   -- NULL in an expense with one total
    sort        INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS apartment_expense_items_by_expense ON apartment_expense_items(expense_id, sort);
"""

MANAGER = "apartment_manager"
# Moves on any change to the apartments or their people: open pages fetch
# them again. Not the "apartment" counter, which the phone watches.
GROUPS_VERSION = "apartment_groups"

# What one fetch hands back at most: a phone that was offline for a while
# shows the latest few, not a flood.
LIMIT = 10


@contextmanager
def connect():
    with _connect(APARTMENT_DB) as conn:
        yield conn


def init_db() -> None:
    APARTMENT_DB.parent.mkdir(parents=True, exist_ok=True)
    with connect() as conn:
        conn.executescript(_SCHEMA)
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(apartment_notifications)")}
        if "apartment_id" not in cols:
            # NULL: for everyone with the tab (those from before apartments).
            conn.execute("ALTER TABLE apartment_notifications ADD COLUMN apartment_id INTEGER")
        if "paid_back_at" not in {r["name"] for r in conn.execute("PRAGMA table_info(apartment_expenses)")}:
            # A manager paid it back to who paid it (who, when); NULL: still owed.
            conn.execute("ALTER TABLE apartment_expenses ADD COLUMN paid_back_by TEXT")
            conn.execute("ALTER TABLE apartment_expenses ADD COLUMN paid_back_at TEXT")
        if "updated_at" not in {r["name"] for r in conn.execute("PRAGMA table_info(apartment_expenses)")}:
            # Last saved by (who, when); NULL: as added.
            conn.execute("ALTER TABLE apartment_expenses ADD COLUMN updated_by TEXT")
            conn.execute("ALTER TABLE apartment_expenses ADD COLUMN updated_at TEXT")
        if "stats_from" not in {r["name"] for r in conn.execute("PRAGMA table_info(apartments)")}:
            # Where the Stats start counting (YYYY-MM-DD; NULL: from the first claim).
            conn.execute("ALTER TABLE apartments ADD COLUMN stats_from TEXT")
        if "frozen_since" not in {r["name"] for r in conn.execute("PRAGMA table_info(apartments)")}:
            # The day its tasks were frozen (YYYY-MM-DD; NULL: not frozen), see "frozen" below.
            conn.execute("ALTER TABLE apartments ADD COLUMN frozen_since TEXT")
        have = {r["name"] for r in conn.execute("PRAGMA table_info(apartment_tasks)")}
        for name, decl in {**_TASK_COLUMNS, **_STATE_COLUMNS, **_INTERNAL_COLUMNS}.items():
            if name not in have:
                conn.execute(f"ALTER TABLE apartment_tasks ADD COLUMN {name} {decl}")
        # Efforts a manager set before everyone estimated them: that
        # manager's estimate (the apartment's maker), once.
        if "effort" in have and not get_version(conn, "effort_votes_migrated"):
            conn.execute(
                "INSERT OR IGNORE INTO apartment_effort_votes(task_id, user, effort) "
                "SELECT t.id, a.created_by, t.effort FROM apartment_tasks t JOIN apartments a ON a.id = t.apartment_id "
                "WHERE t.effort > 0")
            bump(conn, "effort_votes_migrated")
        # Repeating ones from before due days were kept: where they start.
        for r in conn.execute("SELECT * FROM apartment_tasks WHERE repeat != '' AND next_due IS NULL").fetchall():
            conn.execute("UPDATE apartment_tasks SET next_due = ? WHERE id = ?", (_first_due(dict(r)), r["id"]))


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ── who ────────────────────────────────────────────────────────────────────

def is_manager(user: str) -> bool:
    from api.auth import has_permission
    return has_permission(user, MANAGER)


def candidates() -> list[str]:
    """Who can be put in an apartment: any CyanHouse user. Being in one gives
    them the Apartment tab (api/auth.py's visible_panels, member_users)."""
    from api.auth import USERS
    return sorted(USERS)


# Everyone in at least one apartment, for visible_panels (asked on every
# request): read once, again after any change of people.
_members_cache: frozenset[str] | None = None


def member_users() -> frozenset[str]:
    global _members_cache
    if _members_cache is None:
        with connect() as conn:
            _members_cache = frozenset(r["user"] for r in conn.execute("SELECT DISTINCT user FROM apartment_members"))
    return _members_cache


def members_changed() -> None:
    """Call after the change is committed, or a reader could cache the old people."""
    global _members_cache
    _members_cache = None


# ── apartments ─────────────────────────────────────────────────────────────

def groups_version(conn: sqlite3.Connection) -> int:
    return get_version(conn, GROUPS_VERSION)


def _members(conn: sqlite3.Connection, apartment_id: int) -> list[str]:
    return [r["user"] for r in conn.execute(
        "SELECT user FROM apartment_members WHERE apartment_id = ? ORDER BY user", (apartment_id,))]


def _apartment(conn: sqlite3.Connection, r: sqlite3.Row, user: str) -> dict:
    return {"id": r["id"], "name": r["name"], "created_by": r["created_by"], "stats_from": r["stats_from"],
            "frozen_since": r["frozen_since"], "members": _members(conn, r["id"]), "can_manage": is_manager(user)}


def apartment_ids(conn: sqlite3.Connection, user: str) -> list[int]:
    """The apartments `user` reaches: a member of, or (a manager) made."""
    rows = conn.execute(
        "SELECT a.id FROM apartments a WHERE a.id IN "
        "(SELECT apartment_id FROM apartment_members WHERE user = ?)"
        + (" OR a.created_by = ?" if is_manager(user) else "")
        + " ORDER BY a.name COLLATE NOCASE, a.id",
        (user, user) if is_manager(user) else (user,)).fetchall()
    return [r["id"] for r in rows]


def list_apartments(conn: sqlite3.Connection, user: str) -> dict:
    ids = apartment_ids(conn, user)
    rows = {r["id"]: r for r in conn.execute(
        f"SELECT * FROM apartments WHERE id IN ({','.join('?' * len(ids))})", ids)} if ids else {}
    return {"manager": is_manager(user),
            "apartments": [_apartment(conn, rows[i], user) for i in ids]}


def get_apartment(conn: sqlite3.Connection, user: str, apartment_id: int, manage: bool = False) -> sqlite3.Row:
    """The apartment if `user` reaches it (404 otherwise); with `manage`,
    403 unless they are a manager too."""
    row = conn.execute("SELECT * FROM apartments WHERE id = ?", (apartment_id,)).fetchone()
    if row is None or apartment_id not in apartment_ids(conn, user):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such apartment")
    if manage and not is_manager(user):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "only an apartment manager may change it")
    return row


def _clean_members(members: list[str]) -> list[str]:
    allowed = set(candidates())
    unknown = sorted(set(members) - allowed)
    if unknown:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"no such user: {', '.join(unknown)}")
    return sorted(set(members))


def _set_members(conn: sqlite3.Connection, apartment_id: int, members: list[str]) -> None:
    conn.execute("DELETE FROM apartment_members WHERE apartment_id = ?", (apartment_id,))
    conn.executemany("INSERT INTO apartment_members(apartment_id, user) VALUES (?, ?)",
                     [(apartment_id, m) for m in members])


def create_apartment(conn: sqlite3.Connection, user: str, name: str, members: list[str]) -> dict:
    if not is_manager(user):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "only an apartment manager may make one")
    members = _clean_members(members)
    cur = conn.execute("INSERT INTO apartments(name, created_by, created_at) VALUES (?, ?, ?)",
                       (name.strip(), user, _now()))
    _set_members(conn, cur.lastrowid, members)
    bump(conn, GROUPS_VERSION)
    return {**list_apartments(conn, user), "created": cur.lastrowid}


_UNSET = object()


def update_apartment(conn: sqlite3.Connection, user: str, apartment_id: int,
                     name: str | None, members: list[str] | None, stats_from=_UNSET,
                     frozen: bool | None = None) -> dict:
    """stats_from: a YYYY-MM-DD day the Stats count from (claims before it are
    left out, the History keeps them), or None for all of them. frozen: its
    tasks' due days stand still (True) or go on (False); None: as it is."""
    from datetime import date
    a = get_apartment(conn, user, apartment_id, manage=True)
    if frozen is True and a["frozen_since"] is None:
        conn.execute("UPDATE apartments SET frozen_since = ? WHERE id = ?", (_today().isoformat(), apartment_id))
    elif frozen is False and a["frozen_since"] is not None:
        _unfreeze(conn, a)
    if stats_from is not _UNSET:
        if stats_from is not None:
            try:
                date.fromisoformat(stats_from)
            except (TypeError, ValueError):
                raise HTTPException(status.HTTP_400_BAD_REQUEST, "stats_from must be a date (YYYY-MM-DD)") from None
        conn.execute("UPDATE apartments SET stats_from = ? WHERE id = ?", (stats_from, apartment_id))
    if name is not None:
        conn.execute("UPDATE apartments SET name = ? WHERE id = ?", (name.strip(), apartment_id))
    if members is not None:
        _set_members(conn, apartment_id, _clean_members(members))
    bump(conn, GROUPS_VERSION)
    return list_apartments(conn, user)


def delete_apartment(conn: sqlite3.Connection, user: str, apartment_id: int) -> dict:
    """Everything of the apartment goes with it."""
    get_apartment(conn, user, apartment_id, manage=True)
    conn.execute("DELETE FROM apartment_notifications WHERE apartment_id = ?", (apartment_id,))
    conn.execute("DELETE FROM apartments WHERE id = ?", (apartment_id,))
    bump(conn, GROUPS_VERSION)
    return list_apartments(conn, user)


# ── tasks ──────────────────────────────────────────────────────────────────
# What has to be done in an apartment, as a tree: a task and its subtasks,
# each with an icon. Defined by a manager, seen by everyone in it. `sort` is
# the order among siblings.

# A task's attributes, added to the table as they came (its effort is not
# one: everyone in the apartment estimates it, see "effort" below; the old
# `effort` column a manager set is no longer read):
#   repeat        '' (once / not set), 'days', 'weeks' or 'months'
#   repeat_every  every how many of those (1 or more)
#   repeat_day    'months': the day of the month (1-31; a shorter month: its
#                 last day); NULL otherwise
#   start_date    'days'/'weeks': the first time (YYYY-MM-DD), which also
#                 gives a weekly one its weekday; NULL otherwise
#   description   free text, what to do and how
_TASK_COLUMNS = {
    "repeat": "TEXT NOT NULL DEFAULT ''",
    "repeat_every": "INTEGER NOT NULL DEFAULT 1",
    "repeat_day": "INTEGER",
    "start_date": "TEXT",
    "description": "TEXT NOT NULL DEFAULT ''",
}
REPEATS = ("", "days", "weeks", "months")
# Not set by hand: when a repeating task is due next (YYYY-MM-DD; NULL for
# one that doesn't repeat). Set from the repetition, moved on by each claim.
_STATE_COLUMNS = {"next_due": "TEXT"}
# Kept, not shown: the due day the apartment was last told about (notify_due).
_INTERNAL_COLUMNS = {"notified_due": "TEXT"}
_TASK_KEYS = ("id", "parent_id", "name", "icon", "sort", *_TASK_COLUMNS, *_STATE_COLUMNS)


def _task(r: sqlite3.Row) -> dict:
    return {k: r[k] for k in _TASK_KEYS}


def _check_task_fields(f: dict) -> dict:
    """The attributes as stored: checked, and those that don't go with the
    repetition cleared. `f` holds all of them (a whole task)."""
    from datetime import date
    bad = lambda why: HTTPException(status.HTTP_400_BAD_REQUEST, why)  # noqa: E731
    if not isinstance(f["description"], str) or len(f["description"]) > 2000:
        raise bad("description must be text, at most 2000 characters")
    f = {**f, "description": f["description"].strip()}
    if f["repeat"] not in REPEATS:
        raise bad(f"repeat must be one of {REPEATS}")
    if not f["repeat"]:
        return {**f, "repeat_every": 1, "repeat_day": None, "start_date": None}
    if not (isinstance(f["repeat_every"], int) and 1 <= f["repeat_every"] <= 365):
        raise bad("repeat_every must be 1 to 365")
    if f["repeat"] == "months":
        if not (isinstance(f["repeat_day"], int) and 1 <= f["repeat_day"] <= 31):
            raise bad("repeat_day must be 1 to 31")
        return {**f, "start_date": None}
    try:
        date.fromisoformat(f["start_date"] or "")
    except ValueError:
        raise bad("start_date must be a date (YYYY-MM-DD)") from None
    return {**f, "repeat_day": None}


def list_tasks(conn: sqlite3.Connection, user: str, apartment_id: int) -> list[dict]:
    """Each with its effort: the average of everyone's estimates (None: no
    estimate yet), how many there are, and this user's own (or None)."""
    frozen = _frozen_days(get_apartment(conn, user, apartment_id))
    avg = {r[0]: (r[1], r[2]) for r in conn.execute(
        "SELECT v.task_id, AVG(v.effort), COUNT(*) FROM apartment_effort_votes v "
        "JOIN apartment_tasks t ON t.id = v.task_id WHERE t.apartment_id = ? GROUP BY v.task_id", (apartment_id,))}
    mine = {r[0]: r[1] for r in conn.execute(
        "SELECT v.task_id, v.effort FROM apartment_effort_votes v JOIN apartment_tasks t ON t.id = v.task_id "
        "WHERE t.apartment_id = ? AND v.user = ?", (apartment_id, user))}
    out = []
    for r in conn.execute("SELECT * FROM apartment_tasks WHERE apartment_id = ? ORDER BY sort, id", (apartment_id,)):
        a, n = avg.get(r["id"], (None, 0))
        out.append({**_task(r), "next_due": _shift(r["next_due"], frozen), "effort": None if a is None else round(a, 1), "votes": n, "my_vote": mine.get(r["id"])})
    return out


def _effort(conn: sqlite3.Connection, task_id: int) -> float:
    """The task's effort now (0 with no estimate), as a claim keeps it."""
    a = conn.execute("SELECT AVG(effort) FROM apartment_effort_votes WHERE task_id = ?", (task_id,)).fetchone()[0]
    return 0 if a is None else round(a, 1)


def vote_effort(conn: sqlite3.Connection, user: str, apartment_id: int, task_id: int, effort: int | None) -> list[dict]:
    """This user's estimate of a task's effort, 0-5 (None: takes it back).
    Anyone in the apartment estimates; what shows is everyone's average."""
    get_apartment(conn, user, apartment_id)
    _own_task(conn, apartment_id, task_id)
    if effort is None:
        conn.execute("DELETE FROM apartment_effort_votes WHERE task_id = ? AND user = ?", (task_id, user))
    elif isinstance(effort, int) and 0 <= effort <= 5:
        conn.execute("INSERT INTO apartment_effort_votes(task_id, user, effort) VALUES (?, ?, ?) "
                     "ON CONFLICT(task_id, user) DO UPDATE SET effort = excluded.effort", (task_id, user, effort))
    else:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "effort must be 0 to 5")
    bump(conn, GROUPS_VERSION)
    return list_tasks(conn, user, apartment_id)


def _own_task(conn: sqlite3.Connection, apartment_id: int, task_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM apartment_tasks WHERE id = ? AND apartment_id = ?",
                       (task_id, apartment_id)).fetchone()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such task")
    return row


def _check_parent(conn: sqlite3.Connection, apartment_id: int, task_id: int | None, parent_id: int | None) -> None:
    """parent_id must be a task of the same apartment, and not the task
    itself or one under it."""
    p = parent_id
    while p is not None:
        if p == task_id:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "a task can't go under itself")
        p = _own_task(conn, apartment_id, p)["parent_id"]


def _next_sort(conn: sqlite3.Connection, apartment_id: int, parent_id: int | None) -> int:
    row = conn.execute("SELECT MAX(sort) FROM apartment_tasks WHERE apartment_id = ? AND parent_id IS ?",
                       (apartment_id, parent_id)).fetchone()
    return 0 if row[0] is None else row[0] + 1


def create_task(conn: sqlite3.Connection, user: str, apartment_id: int, name: str, icon: str,
                parent_id: int | None, attrs: dict | None = None) -> list[dict]:
    """attrs: any of _TASK_COLUMNS (the rest as their defaults)."""
    apt = get_apartment(conn, user, apartment_id, manage=True)
    _check_parent(conn, apartment_id, None, parent_id)
    a = _check_task_fields({"repeat": "", "repeat_every": 1, "repeat_day": None, "start_date": None, "description": "",
                            **{k: v for k, v in (attrs or {}).items() if k in _TASK_COLUMNS}})
    conn.execute("INSERT INTO apartment_tasks(apartment_id, parent_id, name, icon, sort, next_due, "
                 + ", ".join(_TASK_COLUMNS) + ") VALUES (?, ?, ?, ?, ?, ?" + ", ?" * len(_TASK_COLUMNS) + ")",
                 (apartment_id, parent_id, name.strip(), icon, _next_sort(conn, apartment_id, parent_id),
                  _shift(_first_due(a), -_frozen_days(apt)), *(a[k] for k in _TASK_COLUMNS)))
    bump(conn, GROUPS_VERSION)
    return list_tasks(conn, user, apartment_id)


def update_task(conn: sqlite3.Connection, user: str, apartment_id: int, task_id: int, fields: dict) -> list[dict]:
    """fields: any of name, icon, parent_id (moved under another: last there)."""
    apt = get_apartment(conn, user, apartment_id, manage=True)
    row = _own_task(conn, apartment_id, task_id)
    nullable = ("parent_id", "repeat_day", "start_date")
    fields = {k: v for k, v in fields.items()
              if k in ("name", "icon", "parent_id", *_TASK_COLUMNS) and (v is not None or k in nullable)}
    if any(k in _TASK_COLUMNS for k in fields):
        fields.update(_check_task_fields({**{k: row[k] for k in _TASK_COLUMNS},
                                          **{k: v for k, v in fields.items() if k in _TASK_COLUMNS}}))
        # A repetition changed: it starts over from its first due day.
        if any(fields[k] != row[k] for k in _REPEAT_KEYS):
            fields["next_due"] = _shift(_first_due(fields), -_frozen_days(apt))
    if "parent_id" in fields and fields["parent_id"] != row["parent_id"]:
        _check_parent(conn, apartment_id, task_id, fields["parent_id"])
        fields["sort"] = _next_sort(conn, apartment_id, fields["parent_id"])
    if "name" in fields:
        fields["name"] = fields["name"].strip()
    for k, v in fields.items():
        conn.execute(f"UPDATE apartment_tasks SET {k} = ? WHERE id = ?", (v, task_id))
    bump(conn, GROUPS_VERSION)
    return list_tasks(conn, user, apartment_id)


def move_tasks(conn: sqlite3.Connection, user: str, apartment_id: int, parent_id: int | None,
               ids: list[int]) -> list[dict]:
    """parent_id's subtasks in their new order (dragged in the list): each
    moves under parent_id, if it wasn't there, and gets its index as sort."""
    get_apartment(conn, user, apartment_id, manage=True)
    if len(set(ids)) != len(ids):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "ids must not repeat")
    for n, i in enumerate(ids):
        _own_task(conn, apartment_id, i)
        _check_parent(conn, apartment_id, i, parent_id)
        conn.execute("UPDATE apartment_tasks SET parent_id = ?, sort = ? WHERE id = ?", (parent_id, n, i))
    bump(conn, GROUPS_VERSION)
    return list_tasks(conn, user, apartment_id)


def delete_task(conn: sqlite3.Connection, user: str, apartment_id: int, task_id: int) -> list[dict]:
    """With its subtasks."""
    get_apartment(conn, user, apartment_id, manage=True)
    _own_task(conn, apartment_id, task_id)
    conn.execute("DELETE FROM apartment_tasks WHERE id = ?", (task_id,))
    bump(conn, GROUPS_VERSION)
    return list_tasks(conn, user, apartment_id)


# ── due dates ──────────────────────────────────────────────────────────────
# A repeating task is due on next_due. Claiming it (whoever did it, whenever:
# even days before) moves that on: every N days or weeks, to N days or weeks
# after the claim; on a day of the month, to the next such day after the one
# that was due (claimed early, that one is skipped) -- and never to a day
# already past.
_REPEAT_KEYS = ("repeat", "repeat_every", "repeat_day", "start_date")


def _today():
    from datetime import date
    return date.today()  # the server's local day (Europe/Berlin)


# Frozen (a manager's switch): the apartment's clock stands still on
# frozen_since. The stored due days stay as they are and are shown moved on by
# the days gone by since, so "in 2 days" stays that; what is set or claimed
# meanwhile is stored on that same clock. Unfrozen, the move is written into
# the stored days, once, and they go on from there. No reminders meanwhile.

def _frozen_days(a: sqlite3.Row) -> int:
    """The days gone by since the apartment was frozen (0: it isn't)."""
    from datetime import date
    return max(0, (_today() - date.fromisoformat(a["frozen_since"])).days) if a["frozen_since"] else 0


def _shift(day: str | None, n: int) -> str | None:
    from datetime import date, timedelta
    return (date.fromisoformat(day) + timedelta(days=n)).isoformat() if day and n else day


def _unfreeze(conn: sqlite3.Connection, a: sqlite3.Row) -> None:
    n = f"+{_frozen_days(a)} days"
    # notified_due with it: what was told already is not told again. due_before
    # too: a claim taken back later gives its task a day on the running clock.
    conn.execute("UPDATE apartment_tasks SET next_due = date(next_due, ?), notified_due = date(notified_due, ?) "
                 "WHERE apartment_id = ?", (n, n, a["id"]))
    conn.execute("UPDATE apartment_claims SET due_before = date(due_before, ?) WHERE apartment_id = ?", (n, a["id"]))
    conn.execute("UPDATE apartments SET frozen_since = NULL WHERE id = ?", (a["id"],))


def _on_day(year: int, month: int, day: int):
    """`day` of that month, or its last day when it is shorter."""
    import calendar
    from datetime import date
    return date(year, month, min(day, calendar.monthrange(year, month)[1]))


def _plus_months(d, n: int, day: int):
    m = d.year * 12 + (d.month - 1) + n
    return _on_day(m // 12, m % 12 + 1, day)


def _first_due(f: dict) -> str | None:
    """Where a task's repetition starts: its first day for every N days or
    weeks; the next `repeat_day` from today on for a day of the month."""
    if f["repeat"] in ("days", "weeks"):
        return f["start_date"]
    if f["repeat"] == "months":
        t = _today()
        d = _on_day(t.year, t.month, f["repeat_day"])
        return (d if d >= t else _plus_months(t, 1, f["repeat_day"])).isoformat()
    return None


def _due_after_claim(task: sqlite3.Row, claimed) -> str | None:
    from datetime import date, timedelta
    if task["repeat"] == "days":
        return (claimed + timedelta(days=task["repeat_every"])).isoformat()
    if task["repeat"] == "weeks":
        return (claimed + timedelta(weeks=task["repeat_every"])).isoformat()
    if task["repeat"] == "months":
        due = date.fromisoformat(task["next_due"]) if task["next_due"] else claimed
        nxt = _plus_months(due, task["repeat_every"], task["repeat_day"])
        while nxt <= claimed:
            nxt = _plus_months(nxt, task["repeat_every"], task["repeat_day"])
        return nxt.isoformat()
    return None


# ── claims ─────────────────────────────────────────────────────────────────
# Whoever is free does a task and claims it: who, when, and its effort then
# are kept (with the task's name and icon, should it go). A task with
# subtasks is never claimed itself, only its subtasks.
# What History and Stats count, though, is the task's effort now (everyone's
# estimates may come after its first claims); the kept one only once the task
# is gone.
CLAIMS_SHOWN = 30
_CLAIM_EFFORT = ("COALESCE((SELECT ROUND(AVG(v.effort), 1) FROM apartment_effort_votes v WHERE v.task_id = cl.task_id), "
                 "cl.effort)")
# Anyone in the apartment may give a claim a thumbs down (a task not done
# well), once each: one halves its stars, two quarter them, three or more
# leave none.
_CLAIM_DOWNS = "(SELECT COUNT(*) FROM apartment_claim_downs d WHERE d.claim_id = cl.id)"
_CLAIM_STARS = (f"(({_CLAIM_EFFORT}) * CASE {_CLAIM_DOWNS} WHEN 0 THEN 1.0 WHEN 1 THEN 0.5 "
                "WHEN 2 THEN 0.25 ELSE 0 END)")
_CLAIM_SELECT = (f"SELECT cl.id, cl.task_id, cl.task_name, cl.task_icon, cl.user, cl.claimed_at, "
                 f"{_CLAIM_STARS} AS effort, {_CLAIM_DOWNS} AS downs, "
                 "EXISTS(SELECT 1 FROM apartment_claim_downs d WHERE d.claim_id = cl.id AND d.user = ?) AS my_down "
                 "FROM apartment_claims cl ")


def _claim(r: sqlite3.Row) -> dict:
    return {**{k: r[k] for k in ("id", "task_id", "task_name", "task_icon", "user", "claimed_at", "effort", "downs")},
            "my_down": bool(r["my_down"])}


def list_claims(conn: sqlite3.Connection, user: str, apartment_id: int, limit: int | None = CLAIMS_SHOWN,
                before: int | None = None) -> list[dict]:
    """The newest first; `before` a claim id: those older than it (the next
    page); `limit` None: all of them."""
    get_apartment(conn, user, apartment_id)
    return [_claim(r) for r in conn.execute(
        _CLAIM_SELECT + "WHERE cl.apartment_id = ? AND cl.id < ? ORDER BY cl.id DESC LIMIT ?",
        (user, apartment_id, before if before is not None else 2**62, -1 if limit is None else limit))]


def down_claim(conn: sqlite3.Connection, user: str, apartment_id: int, claim_id: int, down: bool) -> dict:
    """This user's thumbs down on a claim, given (down) or taken back: the
    claim as it is now."""
    get_apartment(conn, user, apartment_id)
    if conn.execute("SELECT 1 FROM apartment_claims WHERE id = ? AND apartment_id = ?",
                    (claim_id, apartment_id)).fetchone() is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such claim")
    if down:
        conn.execute("INSERT OR IGNORE INTO apartment_claim_downs(claim_id, user) VALUES (?, ?)", (claim_id, user))
    else:
        conn.execute("DELETE FROM apartment_claim_downs WHERE claim_id = ? AND user = ?", (claim_id, user))
    bump(conn, GROUPS_VERSION)
    return _claim(conn.execute(_CLAIM_SELECT + "WHERE cl.id = ?", (user, claim_id)).fetchone())


# Stars for buying for the apartment: per person, once a day at most.
SHOP_STARS = 2


def _shop_days(conn: sqlite3.Connection, apartment_id: int, floor: str) -> set[tuple[str, str]]:
    """(user, YYYY-MM-DD) for every day someone bought for the apartment, on
    or after `floor`: shopping items ticked bought (bought_at is UTC: its
    local day counts) and expenses paid (their day)."""
    days = set()
    for r in conn.execute("SELECT bought_by, bought_at FROM apartment_shopping "
                          "WHERE apartment_id = ? AND bought_at IS NOT NULL AND bought_by IS NOT NULL", (apartment_id,)):
        days.add((r["bought_by"], datetime.fromisoformat(r["bought_at"]).astimezone().date().isoformat()))
    for r in conn.execute("SELECT user, day FROM apartment_expenses WHERE apartment_id = ?", (apartment_id,)):
        days.add((r["user"], r["day"]))
    return {(u, d) for u, d in days if d >= floor}


def stats(conn: sqlite3.Connection, user: str, apartment_id: int) -> dict:
    """Per person, for this week (from Monday), this month and all time: how
    many tasks they claimed and the effort (stars) of those. "All time" (and
    the others) start no earlier than the apartment's stats_from, set by a
    manager when the people change: claims before it are left out. Everyone
    in the apartment is listed, with nothing claimed too, and anyone else
    with a claim counted.
    Buying for the apartment earns SHOP_STARS too: once per person and day,
    however much they bought that day (a shopping item they ticked bought,
    or an expense they paid). Worked out here, not stored, so unticking an
    item or deleting an expense takes them back.
    `days`: per person, the stars of each day (YYYY-MM-DD) since stats_from,
    for the Stats chart."""
    from datetime import timedelta
    a = get_apartment(conn, user, apartment_id)
    today = _today()
    floor = a["stats_from"] or ""
    since = {"week": max((today - timedelta(days=today.weekday())).isoformat(), floor),
             "month": max(today.replace(day=1).isoformat(), floor), "all": floor}
    def blank() -> dict:
        return {**{k: {"claims": 0, "effort": 0} for k in since}, "days": {}}

    def add_day(p: dict, day: str, effort: float) -> None:
        p["days"][day] = p["days"].get(day, 0) + effort

    people = {u: blank() for u in _members(conn, a["id"])}
    for r in conn.execute(f"SELECT cl.user, cl.claimed_at, {_CLAIM_STARS} AS effort FROM apartment_claims cl "
                          "WHERE cl.apartment_id = ? AND cl.claimed_at >= ?",
                          (apartment_id, floor)):
        p = people.setdefault(r["user"], blank())
        add_day(p, r["claimed_at"][:10], r["effort"])
        for k, start in since.items():
            if r["claimed_at"] >= start:
                p[k]["claims"] += 1
                p[k]["effort"] += r["effort"]
    for u, day in _shop_days(conn, apartment_id, floor):
        p = people.setdefault(u, blank())
        add_day(p, day, SHOP_STARS)
        for k, start in since.items():
            if day >= start:
                p[k]["effort"] += SHOP_STARS
    for p in people.values():
        for k in since:
            p[k]["effort"] = round(p[k]["effort"], 1)
        p["days"] = {d: round(e, 2) for d, e in sorted(p["days"].items())}
    return {"since": since, "people": [{"user": u, **v} for u, v in sorted(people.items())]}


def _board(conn: sqlite3.Connection, user: str, apartment_id: int) -> dict:
    # This user's most claimed tasks (still there), most first: the Tasks
    # page's shortcuts.
    top = [r[0] for r in conn.execute(
        "SELECT task_id FROM apartment_claims WHERE apartment_id = ? AND user = ? AND task_id IS NOT NULL "
        "GROUP BY task_id ORDER BY COUNT(*) DESC, MAX(id) DESC LIMIT 12", (apartment_id, user))]
    a = get_apartment(conn, user, apartment_id)
    # today: the day the due days are told from (a frozen one's page counts
    # from it, however long it stays open).
    return {"today": _today().isoformat(), "frozen_since": a["frozen_since"],
            "tasks": list_tasks(conn, user, apartment_id), "claims": list_claims(conn, user, apartment_id),
            "me": user, "my_top": top}


def board(conn: sqlite3.Connection, user: str, apartment_id: int) -> dict:
    """The tasks (with when each is due), the latest claims, who asks, and
    the tasks they claim most (my_top)."""
    return _board(conn, user, apartment_id)


def claim_task(conn: sqlite3.Connection, user: str, apartment_id: int, task_id: int) -> dict:
    return claim_tasks(conn, user, apartment_id, [task_id])


def claim_tasks(conn: sqlite3.Connection, user: str, apartment_id: int, task_ids: list[int]) -> dict:
    """Several done at once (all or none): one claim each, in the order given."""
    from datetime import datetime, timedelta
    frozen = _frozen_days(get_apartment(conn, user, apartment_id))
    if not task_ids or len(set(task_ids)) != len(task_ids):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "give each task once")
    now = datetime.now()
    for task_id in task_ids:
        _claim_one(conn, user, apartment_id, task_id, now, now.date() - timedelta(days=frozen))
    bump(conn, GROUPS_VERSION)
    return _board(conn, user, apartment_id)


def _claim_one(conn: sqlite3.Connection, user: str, apartment_id: int, task_id: int, now, day) -> None:
    """`now`: when it was done; `day`: that day on the apartment's clock."""
    task = _own_task(conn, apartment_id, task_id)
    if conn.execute("SELECT 1 FROM apartment_tasks WHERE parent_id = ? LIMIT 1", (task_id,)).fetchone():
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"{task['name']} has subtasks: claim those")
    conn.execute("INSERT INTO apartment_claims(apartment_id, task_id, task_name, task_icon, user, claimed_at, effort, due_before) "
                 "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                 (apartment_id, task_id, task["name"], task["icon"], user, now.isoformat(timespec="seconds"),
                  _effort(conn, task_id), task["next_due"]))
    if task["repeat"]:
        conn.execute("UPDATE apartment_tasks SET next_due = ? WHERE id = ?", (_due_after_claim(task, day), task_id))


def undo_claim(conn: sqlite3.Connection, user: str, apartment_id: int, claim_id: int) -> dict:
    """Takes a claim back -- the claimer or a manager, and only a task's
    latest one: its due day goes back to what it was."""
    get_apartment(conn, user, apartment_id)
    c = conn.execute("SELECT * FROM apartment_claims WHERE id = ? AND apartment_id = ?", (claim_id, apartment_id)).fetchone()
    if c is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such claim")
    if c["user"] != user and not is_manager(user):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "only who claimed it (or a manager) may take it back")
    if c["task_id"] is not None:
        latest = conn.execute("SELECT MAX(id) FROM apartment_claims WHERE task_id = ?", (c["task_id"],)).fetchone()[0]
        if latest != claim_id:
            raise HTTPException(status.HTTP_409_CONFLICT, "only a task's latest claim can be taken back")
        task = conn.execute("SELECT * FROM apartment_tasks WHERE id = ?", (c["task_id"],)).fetchone()
        if task["repeat"]:
            conn.execute("UPDATE apartment_tasks SET next_due = ? WHERE id = ?", (c["due_before"], c["task_id"]))
    conn.execute("DELETE FROM apartment_claims WHERE id = ?", (claim_id,))
    bump(conn, GROUPS_VERSION)
    return _board(conn, user, apartment_id)


# ── shopping ───────────────────────────────────────────────────────────────
# What to buy for the apartment: anyone in it adds a thing, and whoever buys
# some ticks them and marks them bought (who and when are kept; unticked, one
# goes back on the list). The bought ones are the purchase history: the latest
# SHOP_HISTORY are shown.
SHOP_HISTORY = 50

def _shop(r: sqlite3.Row) -> dict:
    return {k: r[k] for k in ("id", "name", "added_by", "added_at", "bought_by", "bought_at")}


def list_shopping(conn: sqlite3.Connection, user: str, apartment_id: int, all: bool = False) -> dict:
    """{items, more}: to buy (oldest first), then the bought ones (latest
    first) -- the latest SHOP_HISTORY of those, or with `all` every one; more:
    whether some bought ones were left out."""
    get_apartment(conn, user, apartment_id)
    to_buy = conn.execute("SELECT * FROM apartment_shopping WHERE apartment_id = ? AND bought_at IS NULL ORDER BY id",
                          (apartment_id,)).fetchall()
    bought = conn.execute("SELECT * FROM apartment_shopping WHERE apartment_id = ? AND bought_at IS NOT NULL "
                          "ORDER BY bought_at DESC, id DESC LIMIT ?",
                          (apartment_id, -1 if all else SHOP_HISTORY + 1)).fetchall()
    more = not all and len(bought) > SHOP_HISTORY
    return {"items": [_shop(r) for r in (*to_buy, *bought[:None if all else SHOP_HISTORY])], "more": more, "me": user}


def add_shopping(conn: sqlite3.Connection, user: str, apartment_id: int, name: str) -> dict:
    get_apartment(conn, user, apartment_id)
    name = name.strip()
    if not name:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "name must not be empty")
    conn.execute("INSERT INTO apartment_shopping(apartment_id, name, added_by, added_at) VALUES (?, ?, ?, ?)",
                 (apartment_id, name, user, _now()))
    bump(conn, GROUPS_VERSION)
    return list_shopping(conn, user, apartment_id)


def set_bought(conn: sqlite3.Connection, user: str, apartment_id: int, item_ids: list[int], bought: bool) -> dict:
    """Several at once (all or none): bought by `user` now, or back to buy."""
    get_apartment(conn, user, apartment_id)
    if not item_ids or len(set(item_ids)) != len(item_ids):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "give each item once")
    now = _now()
    # One removed meanwhile is skipped, not an error.
    for item_id in item_ids:
        conn.execute("UPDATE apartment_shopping SET bought_by = ?, bought_at = ? WHERE id = ? AND apartment_id = ?",
                     (user, now, item_id, apartment_id) if bought else (None, None, item_id, apartment_id))
    bump(conn, GROUPS_VERSION)
    return list_shopping(conn, user, apartment_id)


def delete_shopping(conn: sqlite3.Connection, user: str, apartment_id: int, item_id: int) -> dict:
    """One already gone (a double tap, or someone else was quicker) is no error."""
    get_apartment(conn, user, apartment_id)
    conn.execute("DELETE FROM apartment_shopping WHERE id = ? AND apartment_id = ?", (item_id, apartment_id))
    bump(conn, GROUPS_VERSION)
    return list_shopping(conn, user, apartment_id)


# ── expenses ───────────────────────────────────────────────────────────────
# What was bought for the apartment and for how much: who paid, on which day,
# and a list of items -- each with its price (the total is their sum), or just
# their names and one total. Anyone in the apartment adds one; who added it,
# who paid it or a manager may change or delete it. Shown newest first, the
# latest EXPENSES_SHOWN unless all are asked for.
# An expense is what the apartment owes who paid it: a manager pays it back
# (paid_back_by/at), and from then on it can't be changed or deleted -- unless
# a manager takes the pay-back back.
EXPENSES_SHOWN = 50
MAX_CENTS = 100_000_000  # a million euro: anything above is a typo


def _expense_rows(conn: sqlite3.Connection, user: str, rows: list[sqlite3.Row]) -> list[dict]:
    ids = [r["id"] for r in rows]
    items: dict[int, list[dict]] = {i: [] for i in ids}
    if ids:
        for it in conn.execute(f"SELECT * FROM apartment_expense_items WHERE expense_id IN ({','.join('?' * len(ids))}) "
                               "ORDER BY sort, id", ids):
            items[it["expense_id"]].append({"name": it["name"], "price_cents": it["price_cents"]})
    manager = is_manager(user)
    return [{**{k: r[k] for k in ("id", "user", "day", "total_cents", "created_by", "created_at",
                                  "paid_back_by", "paid_back_at", "updated_by", "updated_at")},
             "itemized": bool(r["itemized"]), "items": items[r["id"]],
             "can_edit": r["paid_back_at"] is None and (manager or user in (r["user"], r["created_by"]))} for r in rows]


def list_expenses(conn: sqlite3.Connection, user: str, apartment_id: int, all: bool = False) -> dict:
    """{expenses, more}: newest first (by day, then as added); more: some
    older ones were left out."""
    get_apartment(conn, user, apartment_id)
    rows = conn.execute("SELECT * FROM apartment_expenses WHERE apartment_id = ? ORDER BY day DESC, id DESC LIMIT ?",
                        (apartment_id, -1 if all else EXPENSES_SHOWN + 1)).fetchall()
    more = not all and len(rows) > EXPENSES_SHOWN
    return {"expenses": _expense_rows(conn, user, rows[:None if all else EXPENSES_SHOWN]), "more": more, "me": user,
            "manager": is_manager(user)}


def _check_expense(conn: sqlite3.Connection, apartment_id: int, paid_by: str, day: str,
                   items: list[dict], total_cents: int | None,
                   was: str | None = None) -> tuple[list[tuple[str, int | None]], int, bool]:
    """(items as stored, total, itemized). With total_cents: one total, the
    items' prices dropped; without: each item needs its price. The payer must
    be in the apartment (or be `was`, who paid it before and may have left)."""
    from datetime import date
    bad = lambda why: HTTPException(status.HTTP_400_BAD_REQUEST, why)  # noqa: E731
    try:
        date.fromisoformat(day)
    except (TypeError, ValueError):
        raise bad("day must be a date (YYYY-MM-DD)") from None
    members = set(_members(conn, apartment_id))
    if paid_by not in members and paid_by != was:
        raise bad(f"{paid_by} is not in the apartment")
    clean = [(str(i.get("name") or "").strip(), i.get("price_cents")) for i in items]
    if not clean or any(not n for n, _ in clean):
        raise bad("give at least one item, each with a name")
    if any(len(n) > 120 for n, _ in clean):
        raise bad("an item's name is at most 120 characters")
    ok = lambda c: isinstance(c, int) and not isinstance(c, bool) and 0 <= c <= MAX_CENTS  # noqa: E731
    if total_cents is not None:
        if not ok(total_cents):
            raise bad("total must be 0 to 1,000,000 euro")
        return [(n, None) for n, _ in clean], total_cents, False
    if any(not ok(c) for _, c in clean):
        raise bad("give each item its price (or one total)")
    return clean, sum(c for _, c in clean), True


def _write_items(conn: sqlite3.Connection, expense_id: int, items: list[tuple[str, int | None]]) -> None:
    conn.execute("DELETE FROM apartment_expense_items WHERE expense_id = ?", (expense_id,))
    conn.executemany("INSERT INTO apartment_expense_items(expense_id, name, price_cents, sort) VALUES (?, ?, ?, ?)",
                     [(expense_id, n, c, k) for k, (n, c) in enumerate(items)])


def add_expense(conn: sqlite3.Connection, user: str, apartment_id: int, paid_by: str | None, day: str,
                items: list[dict], total_cents: int | None, shopping_ids: list[int] | None = None) -> dict:
    """shopping_ids: shopping items this expense bought -- marked bought (by
    who paid) together with it, so they are bought only if it is added."""
    get_apartment(conn, user, apartment_id)
    clean, total, itemized = _check_expense(conn, apartment_id, paid_by or user, day, items, total_cents)
    now = _now()
    cur = conn.execute("INSERT INTO apartment_expenses(apartment_id, user, day, total_cents, itemized, created_by, created_at) "
                       "VALUES (?, ?, ?, ?, ?, ?, ?)",
                       (apartment_id, paid_by or user, day, total, int(itemized), user, now))
    _write_items(conn, cur.lastrowid, clean)
    # Still to buy only (one bought or removed meanwhile is left as it is).
    conn.executemany("UPDATE apartment_shopping SET bought_by = ?, bought_at = ? "
                     "WHERE id = ? AND apartment_id = ? AND bought_at IS NULL",
                     [(paid_by or user, now, i, apartment_id) for i in set(shopping_ids or [])])
    bump(conn, GROUPS_VERSION)
    return list_expenses(conn, user, apartment_id)


def _own_expense(conn: sqlite3.Connection, user: str, apartment_id: int, expense_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM apartment_expenses WHERE id = ? AND apartment_id = ?",
                       (expense_id, apartment_id)).fetchone()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such expense")
    if user not in (row["user"], row["created_by"]) and not is_manager(user):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "only who added it, who paid it or a manager may change it")
    if row["paid_back_at"] is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "it was paid back: it can't be changed")
    return row


def update_expense(conn: sqlite3.Connection, user: str, apartment_id: int, expense_id: int, paid_by: str | None,
                   day: str, items: list[dict], total_cents: int | None) -> dict:
    get_apartment(conn, user, apartment_id)
    row = _own_expense(conn, user, apartment_id, expense_id)
    clean, total, itemized = _check_expense(conn, apartment_id, paid_by or row["user"], day, items, total_cents,
                                             was=row["user"])
    conn.execute("UPDATE apartment_expenses SET user = ?, day = ?, total_cents = ?, itemized = ?, "
                 "updated_by = ?, updated_at = ? WHERE id = ?",
                 (paid_by or row["user"], day, total, int(itemized), user, _now(), expense_id))
    _write_items(conn, expense_id, clean)
    bump(conn, GROUPS_VERSION)
    return list_expenses(conn, user, apartment_id)


def set_paid_back(conn: sqlite3.Connection, user: str, apartment_id: int, expense_ids: list[int], paid: bool) -> dict:
    """A manager pays expenses back (paid False: takes that back); all or
    none. Those already so are left as they are."""
    get_apartment(conn, user, apartment_id, manage=True)
    if not expense_ids or len(set(expense_ids)) != len(expense_ids):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "give each expense once")
    now = _now()
    for expense_id in expense_ids:
        if conn.execute("SELECT 1 FROM apartment_expenses WHERE id = ? AND apartment_id = ?",
                        (expense_id, apartment_id)).fetchone() is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "no such expense")
        if paid:
            conn.execute("UPDATE apartment_expenses SET paid_back_by = ?, paid_back_at = ? WHERE id = ? AND paid_back_at IS NULL",
                         (user, now, expense_id))
        else:
            conn.execute("UPDATE apartment_expenses SET paid_back_by = NULL, paid_back_at = NULL WHERE id = ?", (expense_id,))
    bump(conn, GROUPS_VERSION)
    return list_expenses(conn, user, apartment_id)


def delete_expense(conn: sqlite3.Connection, user: str, apartment_id: int, expense_id: int) -> dict:
    get_apartment(conn, user, apartment_id)
    _own_expense(conn, user, apartment_id, expense_id)
    conn.execute("DELETE FROM apartment_expense_items WHERE expense_id = ?", (expense_id,))
    conn.execute("DELETE FROM apartment_expenses WHERE id = ?", (expense_id,))
    bump(conn, GROUPS_VERSION)
    return list_expenses(conn, user, apartment_id)


# ── due reminders ──────────────────────────────────────────────────────────
# At NOTIFY_HOUR on a task's due day, its apartment's people are told, as one
# notification per apartment listing what came due (the phone shows it, see
# the top of this module). Each due day is told once: a claim moves it on, and
# the next one is told in its turn. Checked every few minutes from then on,
# so a server that was down at 9:00 still tells it when it is back.
NOTIFY_HOUR = 9
NOTIFY_CHECK_SECONDS = 300


def notify_due() -> int:
    """Tells what has come due and was not told yet; how many tasks it told."""
    from datetime import datetime
    now = datetime.now()
    if now.hour < NOTIFY_HOUR:
        return 0
    today = now.date().isoformat()
    told = 0
    with connect() as conn:
        rows = conn.execute(
            "SELECT t.* FROM apartment_tasks t WHERE t.next_due IS NOT NULL AND t.next_due <= ? "
            "AND (t.notified_due IS NULL OR t.notified_due != t.next_due) "
            "AND NOT EXISTS (SELECT 1 FROM apartment_tasks c WHERE c.parent_id = t.id) "
            "AND NOT EXISTS (SELECT 1 FROM apartments a WHERE a.id = t.apartment_id AND a.frozen_since IS NOT NULL) "
            "ORDER BY t.apartment_id, t.next_due, t.sort, t.id", (today,)).fetchall()
        by_apartment: dict[int, list[sqlite3.Row]] = {}
        for r in rows:
            by_apartment.setdefault(r["apartment_id"], []).append(r)
        for apartment_id, tasks in by_apartment.items():
            names = [r["name"] + (" (late)" if r["next_due"] < today else "") for r in tasks]
            title = f"{tasks[0]['name']} is due" if len(tasks) == 1 else f"{len(tasks)} tasks are due"
            add_notification(conn, "CyanHouse", title, ", ".join(names), apartment_id)
            conn.executemany("UPDATE apartment_tasks SET notified_due = next_due WHERE id = ?", [(r["id"],) for r in tasks])
            told += len(tasks)
    return told


_notifier_started = False


def start_notifier() -> None:
    """notify_due every few minutes, in a thread of its own (once)."""
    global _notifier_started
    if _notifier_started:
        return
    _notifier_started = True
    import threading
    import time

    def loop():
        while True:
            try:
                n = notify_due()
                if n:
                    print(f"apartment: told {n} due task(s)")
            except Exception as e:
                print(f"WARNING: apartment due reminders failed: {e}")
            time.sleep(NOTIFY_CHECK_SECONDS)

    threading.Thread(target=loop, name="apartment-due", daemon=True).start()


# ── notifications ──────────────────────────────────────────────────────────

def version(conn: sqlite3.Connection) -> int:
    """The newest notification's id (0: none yet)."""
    row = conn.execute("SELECT MAX(id) FROM apartment_notifications").fetchone()
    return int(row[0] or 0)


def _row(r: sqlite3.Row) -> dict:
    return {k: r[k] for k in ("id", "apartment_id", "created_at", "author", "title", "body")}


def notifications_after(conn: sqlite3.Connection, user: str, after: int) -> list[dict]:
    """Those for `user` newer than `after`, oldest first; at most the newest
    LIMIT. A user's are their apartments' ones and those for everyone."""
    ids = apartment_ids(conn, user)
    mine = f" OR apartment_id IN ({','.join('?' * len(ids))})" if ids else ""
    rows = conn.execute(
        f"SELECT * FROM apartment_notifications WHERE id > ? AND (apartment_id IS NULL{mine}) "
        "ORDER BY id DESC LIMIT ?", (after, *ids, LIMIT)).fetchall()
    return [_row(r) for r in reversed(rows)]


def add_notification(conn: sqlite3.Connection, author: str, title: str, body: str,
                     apartment_id: int | None = None) -> dict:
    """For the apartment's people (None: everyone with the tab)."""
    cur = conn.execute(
        "INSERT INTO apartment_notifications(created_at, author, title, body, apartment_id) VALUES (?, ?, ?, ?, ?)",
        (_now(), author, title.strip(), body.strip(), apartment_id))
    return _row(conn.execute("SELECT * FROM apartment_notifications WHERE id = ?", (cur.lastrowid,)).fetchone())
