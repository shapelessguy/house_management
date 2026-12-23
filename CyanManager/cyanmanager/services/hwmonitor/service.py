"""Monitoring: the PC's sensors (CPU, GPU, memory, network, disks, temperatures, fans,
a game's FPS where the OS has them) read every few seconds and kept for a while, shown in
graphs on a page of its own, on its own port (app.py), as MSI Afterburner shows them.

What there is to read, and how, is the platform's (port.py); other machines' sensors may come
from plugins (plugin.py), the scripts set as "Plugins". The graphs,
as set on the page, are kept in the profile ("hwmonitor").
"""
from __future__ import annotations

import logging
import threading
import time
from collections import deque
from pathlib import Path
from typing import TYPE_CHECKING

from cyanmanager.core.actions import Param
from ..base import BaseService
from .plugin import Plugin
from .port import NAME

if TYPE_CHECKING:
    from .port import SensorsBackend

log = logging.getLogger(__name__)
PORT = 8766
SECTION = "hwmonitor"


class HardwareMonitorService(BaseService):
    name = NAME
    description = "Sensor graphs: CPU, GPU, temps."
    default_enabled = False
    settings = (
        Param("Port", "integer", "where its page is, on this PC", default=PORT),
        Param("Interval", "number", "seconds between readings", default=1.0),
        Param("History", "integer", "minutes of readings kept", default=60),
        Param("Plugins", "string", "Python scripts with fetch(), for other machines' sensors, "
              "separated by ; (empty: none)", required=False, default=""),
        Param("FPS", "boolean", "read a game's framerate (on Windows through the admin helper); "
              "off: not read, nothing asked", default=True),
    )

    def __init__(self, cm, sensors: "SensorsBackend | None"):
        super().__init__(cm)
        self.sensors = sensors
        self._lock = threading.Lock()
        self.meta: dict[str, dict] = {}         # id -> {"group", "name", "unit"}
        self.samples: deque = deque()           # (time, {id: value})
        self.notes: list[str] = []
        self.read_ms = 0.0                      # the CPU time one reading takes, averaged
        self._server = None
        self._server_thread: threading.Thread | None = None
        self.plugins: list[Plugin] = []
        self.plugin_errors: list[str] = []      # why those set that did not load did not
        self._clashes: set[tuple[str, str]] = set()   # (plugin's path, machine) said in the log
        self._apps_lock = threading.Lock()
        self._apps_cache: tuple[float, list[dict]] | None = None   # (when, apps())
        self._batteries_cache: tuple[float, list[dict]] | None = None   # (when, batteries())

    @property
    def available(self) -> str | None:
        return None if self.sensors is not None else "no sensors on this platform yet"

    @property
    def page(self) -> str | None:
        """Its page, while it runs."""
        return f"http://127.0.0.1:{self.setting('Port')}/" if self.running else None

    # ------------------------------------------------------------ lifecycle

    def on_start(self) -> None:
        import uvicorn
        from .app import create_app
        interval = max(0.2, float(self.setting("Interval")))
        self.loop_every = interval
        with self._lock:
            self.samples = deque(maxlen=max(1, int(float(self.setting("History")) * 60 / interval)))
            self.meta, self.notes, self.read_ms = {}, [], 0.0
        self._load_plugins()
        port = int(self.setting("Port"))
        self._server = uvicorn.Server(uvicorn.Config(create_app(self), host="127.0.0.1", port=port,
                                                     log_level="warning", log_config=None,  # under pythonw there is no sys.stdout
                                                     timeout_graceful_shutdown=2))
        self._server_thread = threading.Thread(target=self._serve, name="hardware monitor page", daemon=True)
        self._server_thread.start()
        for _ in range(100):                  # up, or failed (the port taken)
            if self._server.started or not self._server_thread.is_alive():
                break
            self._server_thread.join(0.05)
        if not self._server.started:
            self.on_stop()
            raise RuntimeError(f"cannot listen on port {port} (taken?)")

    def _load_plugins(self) -> None:
        """The scripts set as "Plugins", each loaded as it is alone: one that does not load is
        said in the log, and the others load all the same."""
        self.plugins, self.plugin_errors, self._clashes = [], [], set()
        for path in str(self.setting("Plugins") or "").split(";"):
            path = path.strip()
            if not path:
                continue
            full = Path(path).expanduser()
            if not full.is_absolute():
                full = Path(self.cm.platform.config_dir) / full
            plugin = Plugin(full)
            try:
                if not full.is_file():
                    raise ValueError(f"there is no {full}")
                plugin.load()
            except Exception as e:
                log.warning("hardware monitor plugin %s did not load: %s", full, e)
                self.plugin_errors.append(f"Plugin {full.name}: did not load: "
                                          + (str(e) if isinstance(e, ValueError) else f"{type(e).__name__}: {e}"))
                continue
            self.plugins.append(plugin)
            log.info("hardware monitor plugin %s loaded", full)

    def _serve(self) -> None:
        try:
            self._server.run()
        except SystemExit:          # uvicorn's way to say it did not start
            pass

    def on_stop(self) -> None:
        for plugin in self.plugins:
            plugin.stop()
        self.plugins = []
        if self._server is not None:
            self._server.should_exit = True
            self._server_thread.join(10)
            self._server = None

    def tick(self) -> None:
        start = time.thread_time()
        readings, notes = self.sensors.read() if self.setting("FPS") else self.sensors.read(fps=False)
        cost = (time.thread_time() - start) * 1000
        # each plugin's last answer (its fetch() runs in its own thread: not this one's cost);
        # what goes wrong with one: in the log (plugin.py)
        readings = readings + self._plugins_readings(stale=max(10.0, 3 * self.loop_every))
        now = time.time()
        with self._lock:
            for r in readings:
                self.meta[r["id"]] = {"group": r["group"], "name": r["name"], "unit": r["unit"],
                                      "machine": r.get("machine")}    # None: this PC
            self.samples.append((round(now, 3), {r["id"]: round(float(r["value"]), 3) for r in readings}))
            self.notes = list(notes)
            self.read_ms = cost if not self.read_ms else self.read_ms * 0.9 + cost * 0.1

    def _plugins_readings(self, stale: float) -> list[dict]:
        """A machine is one plugin's: the first in "Plugins" that gives it (its ids are unique in
        that machine only); another one's readings of it are left out, said once in the log."""
        out, owner = [], {}
        for plugin in self.plugins:
            for r in plugin.read(stale=stale):
                m = r["machine"]
                if owner.setdefault(m, plugin) is plugin:
                    out.append(r)
                elif (str(plugin.path), m) not in self._clashes:
                    self._clashes.add((str(plugin.path), m))
                    log.warning("hardware monitor plugin %s: %s is already plugin %s's: its readings of it "
                                "are left out", plugin.path, m, owner[m].path)
        return out

    # ------------------------------------------------------------ what the page asks

    def current(self) -> dict:
        """The sensors there are now (those the last reading had: hardware plugged in or out
        comes and goes), with their value; what cannot be read; the reading's cost."""
        with self._lock:
            last = self.samples[-1][1] if self.samples else {}
            return {"sensors": [{"id": i, **self.meta[i], "value": v} for i, v in last.items()],
                    "notes": list(self.notes), "interval": self.loop_every,
                    "read_ms": round(self.read_ms, 3)}

    def history(self, since: float = 0.0, seconds: float | None = None) -> dict:
        """The readings after `since` (and in the last `seconds`): {"t": [...], "values": {id: [...]}},
        a value None where that sensor was not read."""
        with self._lock:
            rows = list(self.samples)
        if seconds is not None and rows:
            since = max(since, rows[-1][0] - seconds)
        rows = [r for r in rows if r[0] > since]
        ids = {i for _, values in rows for i in values}
        return {"t": [t for t, _ in rows],
                "values": {i: [values.get(i) for _, values in rows] for i in ids}}

    # ------------------------------------------------------------ the top row: applications

    APPS_FRESH = 1.5     # seconds a look at the applications is good for (one scan for every page open)

    def apps(self) -> list[dict]:
        """The profile's applications marked "Show in Monitoring", A-Z: running or not, ready
        (running, and listening on its port if it has one) and what their icon is found by."""
        with self._apps_lock:
            now = time.monotonic()
            if self._apps_cache is None or now - self._apps_cache[0] > self.APPS_FRESH:
                marked = [a for a in self.cm.store.list_apps() if a.monitor_on(self.cm.platform.key)]
                status = {st.name: st for st in self.cm.scan().apps} if marked else {}
                port = {a.name: a.launcher(self.cm.platform.key).port for a in marked}
                running = {a.name: bool(status.get(a.name) and status[a.name].running) for a in marked}
                waited = any(port[n] and running[n] for n in port)
                listening = self.cm.platform.processes.listening() if waited else set()
                out = []
                for a in marked:
                    st = status.get(a.name)
                    out.append({"name": a.name, "running": running[a.name], "icon": a.icon,
                                "ready": running[a.name] and (not port[a.name] or port[a.name] in listening),
                                "app_id": st.app_id if st else "", "exe": st.exe if st else ""})
                self._apps_cache = (now, out)
            return self._apps_cache[1]

    def app_icon(self, name: str, size: int = 64) -> tuple[bytes, str] | None:
        """Its own icon (CyanManager's page sets it), else its program's."""
        a = next((x for x in self.apps() if x["name"] == name), None)
        if a is None:
            return None
        own = self.cm.icon_file(a["icon"]) if a["icon"] else None
        if own is not None:
            return own.read_bytes(), "image/png"
        return self.cm.icon(a["app_id"], a["exe"], size)

    def toggle_app(self, name: str) -> dict:
        """Start it if it is down, shut it down if it runs. Only one marked for Monitoring."""
        if not any(a.name == name and a.monitor_on(self.cm.platform.key) for a in self.cm.store.list_apps()):
            raise ValueError(f"no application {name!r} in Monitoring")
        running = next((st.running for st in self.cm.scan().apps if st.name == name), False)
        if running:
            self.cm.stop_app(name)
        else:
            self.cm.start_app(name)
        with self._apps_lock:
            self._apps_cache = None
        return {"name": name, "running": not running}

    # ------------------------------------------------------------ the top row: batteries

    BATTERIES_FRESH = 15.0   # seconds an answer from CyanHouse is good for

    def batteries(self) -> list[dict]:
        """The wireless devices' charge, as every machine and phone published it to CyanHouse
        (GET /api/batteries: name, charge, connected, published_by, updated_at). Signs in as
        this instance (CYANHOUSE_URL, INSTANCE_ID, INSTANCE_TOKEN in .env), which needs the
        Controls right there. Raises when CyanHouse cannot be asked."""
        with self._apps_lock:
            cached = self._batteries_cache
        now = time.monotonic()
        if cached is not None and now - cached[0] <= self.BATTERIES_FRESH:
            return cached[1]
        import requests
        from cyanmanager.core.env import read_env
        env = read_env(self.cm.platform.config_dir)
        url, user, token = env.get("CYANHOUSE_URL", ""), env.get("INSTANCE_ID", ""), env.get("INSTANCE_TOKEN", "")
        if not (url and user and token):
            raise RuntimeError("set CYANHOUSE_URL, INSTANCE_ID and INSTANCE_TOKEN in .env")
        if "://" not in url:
            url = "https://" + url
        r = requests.get(f"{url.rstrip('/')}/api/batteries", auth=(user, token), timeout=5)
        r.raise_for_status()
        out = r.json()
        with self._apps_lock:
            self._batteries_cache = (now, out)
        return out

    def graphs(self) -> dict:
        return self.cm.store.section(SECTION, {}) or {}

    def set_graphs(self, config: dict) -> dict:
        if not isinstance(config, dict) or not isinstance(config.get("graphs", []), list):
            raise ValueError("the graphs are {\"graphs\": [...], ...}")
        self.cm.store.put_section(SECTION, config)
        return config
