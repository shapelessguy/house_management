"""Sensors: the data the ESP32 boards give, read by one thread for every client.

SENSORS says which board exposes what: device -> {route: the fields its JSON
answer holds}. The boards' addresses are room.ESP32_HOSTS'. Every SENSORS_EVERY
seconds the thread asks each (device, route) at once — GET <host>/<route> — and
keeps the listed fields with the time they came. A reading older than STALE is
"stale": a board that stopped answering shows as such, not as its last values.

New hardware: a line here and the route in its sketch, nothing else.

    snapshot() -> {device: {route: {field: value, ..., "at": ISO time, "stale": bool}}}
"""
from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import requests

from api.config import SENSORS_EVERY
from api.services.room import ESP32_HOSTS

log = logging.getLogger(__name__)

SENSORS: dict[str, dict[str, tuple[str, ...]]] = {
    "main": {},
    "desk": {"air": ("co2", "humidity", "temperature"),
             "strips": ("on",)},     # IR-driven: the last on/off the board sent (null since boot)
}
STALE = max(10.0, 5 * SENSORS_EVERY)
_TIMEOUT = 1.5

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


def init() -> None:
    global _started
    if _started or not _targets():
        return
    _started = True
    threading.Thread(target=_run, name="sensors", daemon=True).start()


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
