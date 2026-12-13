"""Apartment — Home's Apartment tab. For now only its notifications: short
messages for everyone with the tab, which the phone app shows as a
notification (and nothing more) the moment one is added.

They reach the phone through the request it already keeps open,
GET /api/version: its "apartment" counter is the newest notification's id,
and the phone fetches those after the last one it showed
(android_wrapper's AlarmService.kt). Own DB, as calendar.py.
"""
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone

from api.config import APARTMENT_DB
from api.db import connect as _connect

_SCHEMA = """
CREATE TABLE IF NOT EXISTS apartment_notifications (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    author     TEXT NOT NULL,
    title      TEXT NOT NULL,
    body       TEXT NOT NULL DEFAULT ''
);
"""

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


def version(conn: sqlite3.Connection) -> int:
    """The newest notification's id (0: none yet)."""
    row = conn.execute("SELECT MAX(id) FROM apartment_notifications").fetchone()
    return int(row[0] or 0)


def _row(r: sqlite3.Row) -> dict:
    return {k: r[k] for k in ("id", "created_at", "author", "title", "body")}


def notifications_after(conn: sqlite3.Connection, after: int) -> list[dict]:
    """Those newer than `after`, oldest first; at most the newest LIMIT."""
    rows = conn.execute(
        "SELECT * FROM apartment_notifications WHERE id > ? ORDER BY id DESC LIMIT ?", (after, LIMIT)).fetchall()
    return [_row(r) for r in reversed(rows)]


def add_notification(conn: sqlite3.Connection, author: str, title: str, body: str) -> dict:
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    cur = conn.execute(
        "INSERT INTO apartment_notifications(created_at, author, title, body) VALUES (?, ?, ?, ?)",
        (now, author, title.strip(), body.strip()))
    return _row(conn.execute("SELECT * FROM apartment_notifications WHERE id = ?", (cur.lastrowid,)).fetchone())
