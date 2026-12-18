"""Batteries — the charge left in the Bluetooth devices connected to the
house's machines. Each device (phone, PC, ...) publishes what it sees with
POST; GET returns everything last published. Both need the Controls right.
Kept in its own SQLite file, one row per Bluetooth device name."""
import time

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from api.auth import require_user
from api.config import API_DATA_DIR
from api.db import connect

router = APIRouter(prefix="/api/batteries", tags=["batteries"])

PANEL = "controls"  # gates the whole router behind permissions.visibility -- see api/auth.py

DB = API_DATA_DIR / "batteries.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS batteries (
    name         TEXT PRIMARY KEY,
    charge       INTEGER NOT NULL,
    connected    INTEGER NOT NULL,
    published_by TEXT NOT NULL,
    updated_at   INTEGER NOT NULL
);
"""


def init() -> None:
    with connect(DB) as conn:
        conn.executescript(SCHEMA)


class BatteryIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    charge: int = Field(ge=0, le=100, description="remaining charge, percent")
    connected: bool


@router.post("")
def publish(body: BatteryIn, user: str = Depends(require_user)):
    now = int(time.time())
    with connect(DB) as conn:
        conn.execute(
            "INSERT INTO batteries(name, charge, connected, published_by, updated_at) "
            "VALUES(?, ?, ?, ?, ?) ON CONFLICT(name) DO UPDATE SET "
            "charge = excluded.charge, connected = excluded.connected, "
            "published_by = excluded.published_by, updated_at = excluded.updated_at",
            (body.name, body.charge, int(body.connected), user, now),
        )
    return {**body.model_dump(), "published_by": user, "updated_at": now}


@router.get("")
def all_batteries():
    with connect(DB) as conn:
        rows = conn.execute(
            "SELECT name, charge, connected, published_by, updated_at "
            "FROM batteries ORDER BY name COLLATE NOCASE").fetchall()
    return [{**dict(r), "connected": bool(r["connected"])} for r in rows]
