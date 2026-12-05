"""What most services share: running flag, a stop event, a worker thread, their settings."""
from __future__ import annotations

import inspect
import logging
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Any

from cyanmanager.core import deps
from cyanmanager.core.services import State
from cyanmanager.core.env import read_env

if TYPE_CHECKING:
    from cyanmanager.core.manager import CyanManager

log = logging.getLogger(__name__)


class BaseService:
    name = ""
    description = ""
    default_enabled = False
    settings: tuple = ()
    loop_every: float | None = None    # seconds between tick()s on the worker thread; None: no worker
    # True: it is not ready when on_start() returns (a model loading, a program starting): it
    # stays STARTING until it calls loaded() (or failed())
    loads_in_background = False

    def __init__(self, cm: "CyanManager"):
        self.cm = cm
        self._running = False
        self._state = State.STOPPED
        self.error = ""                  # why it FAILED
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # ------------------------------------------------------------ what a service overrides

    @property
    def available(self) -> str | None:
        return None

    def on_start(self) -> None:
        pass

    def on_stop(self) -> None:
        pass

    def tick(self) -> None:
        pass

    @property
    def folder(self) -> Path:
        """services/<name>/: its requirements.txt is here; by its name, the platform's install script."""
        return Path(inspect.getfile(type(self))).parent

    @property
    def requirements(self) -> Path | None:
        """Its own requirements.txt, if it has one (core/deps.py)."""
        path = self.folder / "requirements.txt"
        return path if path.is_file() else None

    # ------------------------------------------------------------ lifecycle

    @property
    def running(self) -> bool:
        return self._running

    @property
    def phase(self) -> State:
        return self._state

    def loaded(self) -> None:
        """Ready (a service that loads_in_background says so)."""
        if self._running:
            self._state, self.error = State.RUNNING, ""

    def loading(self) -> None:
        """Not ready again, while still on (what it runs died and is starting over)."""
        if self._running:
            self._state = State.STARTING

    def failed(self, error: str) -> None:
        """It will not become ready: on, but FAILED, with why."""
        log.warning("%s failed: %s", self.name, error)
        if self._running:
            self._state, self.error = State.FAILED, error

    def in_background(self, load, what: str = "loading") -> None:
        """Run load() on its own thread: loaded() after it; if it raises, failed() and on_stop(),
        so that what it took (a GPU's memory) is given back."""
        def run():
            try:
                load()
                self.loaded()
                return
            except Exception as e:
                log.exception("%s: %s failed", self.name, what)
                self.failed(f"{what} failed: {e}")
            try:              # out of the except: its traceback no longer holds what load() made
                self.on_stop()
            except Exception:
                log.exception("%s: cleaning up after it failed", self.name)
        threading.Thread(target=run, name=f"{self.name} {what}", daemon=True).start()

    def start(self) -> None:
        if self._running:
            return
        absent = deps.missing(self.requirements)
        why = ("not installed: " + ", ".join(absent)) if absent else self.available
        if why:
            raise RuntimeError(why)
        self._stop.clear()
        self._state, self.error = State.STARTING, ""
        try:
            self.on_start()
        except Exception:
            self._state = State.STOPPED
            raise
        self._running = True
        if not self.loads_in_background:
            self._state = State.RUNNING
        if self.loop_every is not None:
            self._thread = threading.Thread(target=self._loop, name=self.name, daemon=True)
            self._thread.start()

    def stop(self) -> None:
        if not self._running:
            return
        self._state = State.STOPPING
        self._running = False
        self._stop.set()
        try:
            if self._thread is not None:
                self._thread.join(10)
                self._thread = None
            self.on_stop()
        finally:
            self._state = State.STOPPED

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception:
                log.exception("%s: tick failed", self.name)
            self._stop.wait(self.loop_every)

    def sleep(self, seconds: float) -> bool:
        """Wait, unless stopped meanwhile: True if it was."""
        return self._stop.wait(seconds)

    # ------------------------------------------------------------ helpers

    def setting(self, key: str) -> Any:
        return self.cm.services.settings(self.name).get(key)

    def env(self, key: str, default: str = "") -> str:
        return read_env(self.cm.platform.config_dir).get(key, default).strip()
