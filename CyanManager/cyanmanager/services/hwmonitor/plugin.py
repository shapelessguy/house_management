"""The hardware monitor's plugin: a Python script that reads other machines (over SSH, an
HTTP API, a serial port...) and gives their sensors to the graphs, as this PC's.

The scripts are the service's "Plugins" setting (paths separated by ";"; relative: from the
config folder), each loaded when the service starts, as if it were the only one. It must have a function `fetch()`, which CyanManager calls
once a reading (every "Interval" seconds), in a thread of its own: a slow plugin does not
hold up this PC's readings, and while its fetch() is still running, the readings it misses
are not asked again.

fetch() returns, as a dict or as its JSON text, the machines it read, each with its sensors
in the format the page has for this PC's:

    {
      "NAS": [
        {"id": "cpu:load", "group": "CPU",    "name": "CPU usage", "unit": "%",  "value": 12.5},
        {"id": "temp:hdd", "group": "Disk",   "name": "HDD 1",     "unit": "°C", "value": 41}
      ],
      "Router": [...]
    }

  machine   a name, not empty: shown with its sensors ("NAS · CPU", "NAS CPU usage")
  id        a text, not empty, once per machine: the same sensor keeps the same id
  group     one of GROUPS
  name      a text, not empty, as shown
  unit      a text ("" for none). Those the page knows: %, °C, MHz, W, RPM, B, B/s, fps, ms
  value     a number (not a boolean, not NaN or infinite)

Each sensor has those six keys and no other. Anything else, and the whole answer is turned
down: nothing of it is shown, the last good one neither. Why, as a fetch() that raises or
does not answer: in CyanManager's log (once as it starts, once as it ends), not on the page,
where its sensors just stop. A plugin may also have `close()`, called when the service stops.
"""
from __future__ import annotations

import importlib.util
import json
import logging
import math
import sys
import threading
import time
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

GROUPS = ("CPU", "GPU", "Memory", "Network", "Disk", "Board", "FPS")
KEYS = {"id", "group", "name", "unit", "value"}


def check(answer: Any) -> dict[str, list[dict]]:
    """fetch()'s answer, as {machine: [sensor]}; ValueError saying what is wrong with it."""
    if isinstance(answer, (str, bytes)):
        try:
            answer = json.loads(answer)
        except ValueError as e:
            raise ValueError(f"not JSON: {e}") from None
    if not isinstance(answer, dict):
        raise ValueError(f"not an object of machines but {type(answer).__name__}")
    for machine, sensors in answer.items():
        if not isinstance(machine, str) or not machine.strip():
            raise ValueError(f"a machine's name is not a text, or empty: {machine!r}")
        if not isinstance(sensors, list):
            raise ValueError(f"{machine}: not a list of sensors but {type(sensors).__name__}")
        seen = set()
        for i, s in enumerate(sensors):
            where = f"{machine}, sensor {i + 1}"
            if not isinstance(s, dict):
                raise ValueError(f"{where}: not an object but {type(s).__name__}")
            if set(s) != KEYS:
                missing, extra = KEYS - set(s), set(s) - KEYS
                raise ValueError(f"{where}: " + "; ".join(
                    ([f"missing {', '.join(sorted(missing))}"] if missing else [])
                    + ([f"unknown {', '.join(sorted(map(str, extra)))}"] if extra else [])))
            for key in ("id", "name"):
                if not isinstance(s[key], str) or not s[key].strip():
                    raise ValueError(f"{where}: {key} is not a text, or empty: {s[key]!r}")
            where = f"{machine}, {s['id']}"
            if s["id"] in seen:
                raise ValueError(f"{where}: the id is there twice")
            seen.add(s["id"])
            if s["group"] not in GROUPS:
                raise ValueError(f"{where}: group {s['group']!r} is not one of {', '.join(GROUPS)}")
            if not isinstance(s["unit"], str):
                raise ValueError(f"{where}: unit is not a text: {s['unit']!r}")
            v = s["value"]
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
                raise ValueError(f"{where}: value is not a number: {v!r}")
    return answer


class Plugin:
    """The script, in its own thread: fetch() when asked, its last answer kept, checked."""

    def __init__(self, path: Path):
        self.path = path
        self.name = path.stem
        self.module = None
        self.at = 0.0
        self.readings: list[dict] = []     # its last good answer, as this PC's readings
        self.error = ""                    # why there is none
        self._go = threading.Event()
        self._stop = False
        self._busy = False
        self._said = ""                    # the failure written in the log, until it answers again
        self._thread: threading.Thread | None = None

    def load(self) -> None:
        spec = importlib.util.spec_from_file_location(f"cyanmanager_hwmonitor_plugin_{self.name}", self.path)
        module = importlib.util.module_from_spec(spec)
        sys.path.insert(0, str(self.path.parent))      # its own helpers, next to it
        try:
            spec.loader.exec_module(module)
        finally:
            sys.path.remove(str(self.path.parent))
        if not callable(getattr(module, "fetch", None)):
            raise ValueError("it has no fetch() function")
        self.module = module
        self._thread = threading.Thread(target=self._run, name="hardware monitor plugin", daemon=True)
        self._thread.start()

    def ask(self) -> None:
        """fetch() now, unless the last one is still running."""
        if not self._busy:
            self._go.set()

    def _run(self) -> None:
        while True:
            self._go.wait()
            self._go.clear()
            if self._stop:
                return
            self._busy = True
            try:
                answer = check(self.module.fetch())
                self.readings = [{**s, "id": f"@{machine}:{s['id']}", "machine": machine, "value": float(s["value"])}
                                 for machine, sensors in answer.items() for s in sensors]
                self.error, self.at = "", time.monotonic()
            except ValueError as e:
                self._failed(f"its answer was turned down: {e}")
            except Exception as e:
                self._failed(f"fetch() failed: {type(e).__name__}: {e}")
            else:
                if self._said:
                    log.info("hardware monitor plugin %s: answers again", self.name)
                    self._said = ""
            finally:
                self._busy = False

    def _failed(self, why: str) -> None:
        self.readings, self.error = [], why
        # in the log once, as it starts failing (not every reading: "back in 4 s", "back in 3 s"...)
        if not self._said:
            log.warning("hardware monitor plugin %s: %s", self.name, why)
        self._said = why

    def read(self, stale: float) -> list[dict]:
        """Its last good answer (none older than `stale` seconds); then it is asked for the next."""
        readings = []
        if self.error:
            pass
        elif self.at and time.monotonic() - self.at > stale:
            if not self._said:
                self._said = f"no answer for {stale:.0f} s"
                log.warning("hardware monitor plugin %s: %s", self.name, self._said)
        else:
            readings = self.readings
        self.ask()
        return readings

    def stop(self) -> None:
        self._stop = True
        self._go.set()
        close = getattr(self.module, "close", None)
        if callable(close):
            try:
                close()
            except Exception:
                log.exception("hardware monitor plugin %s: close() failed", self.name)
