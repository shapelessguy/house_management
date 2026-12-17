"""Sensors: the data the ESP32 boards give, read by one thread for every client.

SENSORS says which board exposes what: device -> {route: the fields its JSON
answer holds}. The boards' addresses are room.ESP32_HOSTS'. Every SENSORS_EVERY
seconds the thread asks each (device, route) at once — GET <host>/<route> — and
keeps the listed fields with the time they came. A reading older than STALE is
"stale": a board that stopped answering shows as such, not as its last values.

New hardware: a line here and the route in its sketch, nothing else.
SIMULATED: the routes whose board is not there yet: made-up values that wander
like real ones (and "simulated": true), no request. Take a route out when it is.

    snapshot() -> {device: {route: {field: value, ..., "at": ISO time, "stale": bool}}}
"""
from __future__ import annotations

import logging
import math
import random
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
    "desk": {"air": ("co2", "humidity", "temperature")},
}
SIMULATED: set[tuple[str, str]] = {("desk", "air")}
# field -> (start, low, high, the most it moves at one reading)
_FAKE = {"co2": (650.0, 420.0, 1600.0, 15.0), "humidity": (48.0, 30.0, 70.0, 0.3),
         "temperature": (21.5, 17.0, 27.0, 0.05)}
# The made-up CO2 goes up and down in a wave (ppm, s), past both of the panel's thresholds
FAKE_CO2 = (420.0, 1800.0, 600.0)
STALE = max(10.0, 5 * SENSORS_EVERY)
_TIMEOUT = 1.5

_lock = threading.Lock()
_readings: dict[tuple[str, str], tuple[float, dict]] = {}   # (device, route) -> (time, fields)
_failing: set[tuple[str, str]] = set()                      # logged once, until it answers again
_started = False


def _simulate(key: tuple[str, str], fields: tuple[str, ...]) -> dict:
    with _lock:
        last = (_readings.get(key) or (0, {}))[1]
    out = {}
    for f in fields:
        start, low, high, step = _FAKE.get(f, (0.0, 0.0, 100.0, 1.0))
        v = min(high, max(low, (last.get(f) if last.get(f) is not None else start) + random.uniform(-step, step)))
        if f == "co2":
            low, high, period = FAKE_CO2
            wave = (1 - math.cos(2 * math.pi * time.time() / period)) / 2
            v = low + (high - low) * wave + random.uniform(-step, step)
        out[f] = round(v) if f == "co2" else round(v, 1)
    return {**out, "simulated": True}


def _read(device: str, route: str, fields: tuple[str, ...]) -> None:
    key = (device, route)
    if key in SIMULATED:
        got = _simulate(key, fields)
        with _lock:
            _readings[key] = (time.time(), got)
        return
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
