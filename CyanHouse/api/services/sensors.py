"""Sensors: the data the ESP32 boards give, read by one thread for every client.

SENSORS says which board exposes what: device -> {route: the fields its JSON
answer holds}. The boards' addresses are room.ESP32_HOSTS'. Every SENSORS_EVERY
seconds the thread asks each (device, route) at once — GET <host>/<route> — and
keeps the listed fields with the time they came. A reading older than STALE is
"stale": a board that stopped answering shows as such, not as its last values.

New hardware: a line here and the route in its sketch, nothing else.

History: every SENSORS_HISTORY_EVERY seconds (on :00, :10, ...) a second thread writes every
numeric field of every reading that isn't stale to SENSORS_DB, stamped with
that time; rows older than HISTORY_KEEP go.

    snapshot() -> {device: {route: {field: value, ..., "at": ISO time, "stale": bool}}}
    history(device=None, route=None) -> {device: {route: {"t": [epoch s], field: [value | None]}}}
"""
from __future__ import annotations

import logging
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import requests

from api.config import SENSORS_DB, SENSORS_EVERY, SENSORS_HISTORY_EVERY
from api.services.room import ESP32_HOSTS

log = logging.getLogger(__name__)

SENSORS: dict[str, dict[str, tuple[str, ...]]] = {
    "main": {},
    "desk": {"air": ("co2", "humidity", "temperature")},
}
STALE = max(10.0, 5 * SENSORS_EVERY)
_TIMEOUT = 1.5
HISTORY_KEEP = 24 * 3600

_lock = threading.Lock()
_readings: dict[tuple[str, str], tuple[float, dict]] = {}   # (device, route) -> (time, fields)
_failing: set[tuple[str, str]] = set()                      # logged once, until it answers again
_started = False


def _read(device: str, route: str, fields: tuple[str, ...]) -> None:
    key = (device, route)
    try:
        r = requests.get(f"{ESP32_HOSTS[device]}/{route}", timeout=min(_TIMEOUT, SENSORS_EVERY))
        r.raise_for_status()
        data = r.json()
        got = {f: data.get(f) for f in fields}
    except Exception as e:
        if key not in _failing:
            _failing.add(key)
            log.warning("sensors: %s/%s: %s", device, route, e)
        return
    _failing.discard(key)
    with _lock:
        _readings[key] = (time.time(), got)


def _targets() -> list[tuple[str, str, tuple[str, ...]]]:
    return [(d, r, f) for d, routes in SENSORS.items() if d in ESP32_HOSTS for r, f in routes.items()]


def _run() -> None:
    targets = _targets()
    with ThreadPoolExecutor(max_workers=max(1, len(targets)), thread_name_prefix="sensor") as pool:
        while True:
            began = time.monotonic()
            for f in [pool.submit(_read, *t) for t in targets]:
                f.result()
            time.sleep(max(0.0, SENSORS_EVERY - (time.monotonic() - began)))


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(SENSORS_DB, timeout=15)
    conn.execute("""CREATE TABLE IF NOT EXISTS samples (
        t INTEGER NOT NULL, device TEXT NOT NULL, route TEXT NOT NULL, field TEXT NOT NULL, value REAL,
        PRIMARY KEY (device, route, field, t)) WITHOUT ROWID""")
    conn.execute("CREATE INDEX IF NOT EXISTS samples_t ON samples (t)")
    return conn


def _record(at: int) -> None:
    """The readings as they are now, stamped `at` (epoch s, a multiple of SENSORS_HISTORY_EVERY)."""
    now = time.time()
    with _lock:
        readings = dict(_readings)
    rows = [(at, d, r, f, float(v))
            for (d, r), (read_at, fields) in readings.items() if now - read_at <= STALE
            for f, v in fields.items() if isinstance(v, (int, float)) and not isinstance(v, bool)]
    with _connect() as conn:
        conn.executemany("INSERT OR REPLACE INTO samples VALUES (?, ?, ?, ?, ?)", rows)
        conn.execute("DELETE FROM samples WHERE t < ?", (at - HISTORY_KEEP,))
    conn.close()


def _run_history() -> None:
    while True:
        # Up to the next multiple of SENSORS_HISTORY_EVERY seconds.
        step = SENSORS_HISTORY_EVERY
        time.sleep(step - time.time() % step)
        at = int(time.time()) // step * step
        try:
            _record(at)
        except Exception as e:
            log.warning("sensors: history: %s", e)


def init() -> None:
    global _started
    if _started or not _targets():
        return
    _started = True
    threading.Thread(target=_run, name="sensors", daemon=True).start()
    threading.Thread(target=_run_history, name="sensors-history", daemon=True).start()


def history(device: str | None = None, route: str | None = None) -> dict:
    """The last HISTORY_KEEP of samples, oldest first, one shared "t" list per route
    (a field missing in a sample is None there)."""
    sql, args = "SELECT t, device, route, field, value FROM samples WHERE t >= ?", [int(time.time()) - HISTORY_KEEP]
    if device:
        sql += " AND device = ?"; args.append(device)
    if route:
        sql += " AND route = ?"; args.append(route)
    with _connect() as conn:
        rows = conn.execute(sql + " ORDER BY t", args).fetchall()
    conn.close()
    grouped: dict[tuple[str, str], dict[int, dict[str, float]]] = {}
    for t, d, r, f, v in rows:
        grouped.setdefault((d, r), {}).setdefault(t, {})[f] = v
    out: dict = {}
    for (d, r), by_t in grouped.items():
        ts = sorted(by_t)
        fields = sorted({f for row in by_t.values() for f in row})
        out.setdefault(d, {})[r] = {"t": ts, **{f: [by_t[t].get(f) for t in ts] for f in fields}}
    return out


def snapshot() -> dict:
    now = time.time()
    out: dict = {d: {} for d in SENSORS}
    with _lock:
        readings = dict(_readings)
    for d, r, _ in _targets():
        at, fields = readings.get((d, r), (None, {}))
        out[d][r] = {**fields, "at": datetime.fromtimestamp(at, timezone.utc).isoformat() if at else None,
                     "stale": at is None or now - at > STALE}
    return out
