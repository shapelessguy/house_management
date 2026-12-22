"""Services: the parts of CyanManager that keep running, as the old CyanManager's threads.

A service is anything with a name, start(), stop() and `running`; it lives in
cyanmanager/services/<name>/ and is registered from there: this only decides when it runs.
The profile says which are on ("services": {"Volume": {"enabled": true}}); a
service the profile does not mention runs if it is on by default. On a profile
switch, or an on/off from the page, the running set is brought in line.

A service may also have
  settings   a tuple of actions.Param: what the page lets set, kept in the profile as
             "services": {<name>: {"settings": {...}}}; read with ServiceManager.settings().
             A running service restarts when they change, unless restart_on_settings is
             False (it reads them as it goes)
  actions()  the actions it offers (hotkeys, the API, a language model): run_action() runs
             any of them, the core's included
  requirements  the path of its own requirements.txt (deps.py): while any is missing it
             cannot run, and install() fetches them
  folder     its folder: by its name the platform may have an install script for it, which
             brings what pip cannot (a program, a driver); install() runs it too
"""
from __future__ import annotations

import inspect
import logging
import threading
import time
from dataclasses import replace
from pathlib import Path
from enum import Enum
from typing import TYPE_CHECKING, Any, Protocol

from . import deps
from .actions import Action, Param, default_actions

if TYPE_CHECKING:
    from .manager import CyanManager

log = logging.getLogger(__name__)


class State(str, Enum):
    """Where a service is in its life, as the old CyanManager showed it: starting and stopping
    are on the way (a model loading, a program not answering yet)."""
    STOPPED = "stopped"
    STARTING = "starting"
    RUNNING = "running"
    STOPPING = "stopping"
    FAILED = "failed"


# what the page shows for a service: its State, or one of these before it can run
STATUSES = ("not_installed", "installing", "install_failed", "unavailable") + tuple(s.value for s in State)


class Service(Protocol):
    name: str
    description: str
    default_enabled: bool

    @property
    def available(self) -> str | None:
        """None if it can run here, else why not (no backend on this OS...)."""
        ...

    @property
    def running(self) -> bool: ...

    @property
    def phase(self) -> State:
        """STARTING until it is ready, FAILED if it never became so (its error says why)."""
        ...

    def start(self) -> None: ...

    def stop(self) -> None: ...


class ServiceManager:
    def __init__(self, cm: "CyanManager"):
        self.cm = cm
        self._services: dict[str, Service] = {}
        self._errors: dict[str, str] = {}
        self._installing: set[str] = set()
        self._logs: dict[str, str] = {}       # each service's last install: everything it said
        self._lock = threading.RLock()
        self._each: dict[str, threading.Lock] = {}   # one service's start/stop at a time
        self._profile: str | None = None
        self._active = False          # between start_all() and stop_all()
        self.last_interaction = time.time()   # someone used the PC: a key, the page, the phone

    def touch(self) -> None:
        self.last_interaction = time.time()

    def register(self, service: Service) -> None:
        self._services[service.name] = service
        self._each[service.name] = threading.Lock()

    def get(self, name: str) -> Service:
        if name not in self._services:
            raise KeyError(f"no service {name!r}")
        return self._services[name]

    def why_not(self, s: Service) -> str | None:
        """None if it can run here, else why not: its packages first (available may import them)."""
        if s.name in self._installing:     # pip says a package is there before what it needs is
            return "installing"
        absent = deps.missing(getattr(s, "requirements", None))
        if absent:
            return "not installed: " + ", ".join(absent)
        return s.available

    def thumbnail(self, name: str) -> Path | None:
        """Its picture on the page: thumbnail.png in its folder, if it has one."""
        s = self.get(name)
        folder = getattr(s, "folder", None) or Path(inspect.getfile(type(s))).parent   # not every one is a BaseService
        path = folder / "thumbnail.png"
        return path if path.is_file() else None

    def _script(self, s: Service) -> Path | None:
        """The platform's install script for it, if there is one."""
        folder, script = getattr(s, "folder", None), self.cm.platform.install_script
        if folder is None or script is None or self.cm.platform.run_script is None:
            return None
        path = script(folder.name)
        return path if path is not None and path.is_file() else None

    def installable(self, s: Service) -> bool:
        """Something to install would let it run: its packages, or its own script."""
        if deps.missing(getattr(s, "requirements", None)):
            return self.cm.platform.install_packages is not None
        return self._script(s) is not None and s.available is not None

    def install(self, name: str) -> None:
        """Its packages (pip), then its script, in the background; it starts after, if it is on."""
        s = self.get(name)
        if name in self._installing or not self.installable(s):
            return
        self._installing.add(name)
        self._errors.pop(name, None)
        self.reconcile()                   # stopped while pip replaces what it has loaded

        # what it says is in its log as it is said: the page shows it while it runs
        self._logs[name] = ""

        def said_now(line: str) -> None:
            self._logs[name] += line

        def run():
            ok, out = True, []
            try:
                req = getattr(s, "requirements", None)
                if deps.missing(req):
                    said_now(f"$ pip install -r {req.name}\n")
                    ok, said = self.cm.platform.install_packages(req, said_now)
                    out.append(f"$ pip install -r {req.name}\n{said}")
                script = self._script(s)
                if ok and script is not None and s.available is not None:
                    # where a program it brings goes: <config dir>/tools/, where Programs looks
                    env = {"CYANMANAGER_CONFIG": str(self.cm.platform.config_dir),
                           "CYANMANAGER_TOOLS": str(self.cm.platform.config_dir / "tools")}
                    said_now(f"\n$ {script.name}\n")
                    ok, said = self.cm.platform.run_script(script, env, said_now)
                    out.append(f"$ {script.name}\n{said}")
                if not ok:
                    self._errors[name] = "install failed: " + deps.summary(out[-1])
            except Exception as e:
                log.exception("installing %s failed", name)
                out.append(f"{type(e).__name__}: {e}")
                self._errors[name] = f"install failed: {e}"
            self._logs[name] = "\n\n".join(out)
            self._installing.discard(name)
            self.reconcile()
        threading.Thread(target=run, name=f"install {name}", daemon=True).start()

    def install_log(self, name: str) -> str:
        """Everything its last install said."""
        self.get(name)
        return self._logs.get(name, "")

    def enabled(self, name: str) -> bool:
        cfg = self.cm.store.get_services().get(name, {})
        return bool(cfg.get("enabled", self.get(name).default_enabled))

    # ------------------------------------------------------------ lifecycle

    def start_all(self) -> None:
        """Run the profile's services, and follow its changes from now on."""
        self._active = True
        self._profile = self.cm.store.profile
        self.cm.store.subscribe(self._store_changed)
        self.reconcile()

    def exiting(self) -> None:
        """CyanManager is about to end (quit, restart, the session's end): each running
        service's on_exit(), if it has one, before any of them stops. Not on a profile
        switch or a service turned off: those only stop them."""
        for s in list(self._services.values()):
            hook = getattr(s, "on_exit", None)
            if hook is not None and s.running:
                try:
                    hook()
                except Exception:
                    log.exception("%s: on_exit failed", s.name)

    def stop_all(self) -> None:
        self._active = False
        self.cm.store.unsubscribe(self._store_changed)
        with self._lock:
            for s in reversed(list(self._services.values())):
                self._stop(s)

    def _store_changed(self) -> None:
        # called under the store's lock: the services read the store, so not from here
        if self.cm.store.profile != self._profile:
            self._profile = self.cm.store.profile
            self.restart_all()
        else:
            threading.Thread(target=self.reconcile, name="services", daemon=True).start()

    def restart_all(self) -> None:
        """Another profile, as the old CyanManager: every service stops, and starts again (if
        the profile has it on) as soon as it has stopped: one slow to stop holds back only itself."""
        def again(s: Service) -> None:
            with self._each[s.name]:
                self._stop(s)
                if self._active and self.enabled(s.name) and self.why_not(s) is None:
                    self._start(s)
        for s in list(self._services.values()):
            threading.Thread(target=again, args=(s,), name=f"restart {s.name}", daemon=True).start()

    def reconcile(self) -> None:
        if not self._active:
            return
        with self._lock:
            for s in self._services.values():
                with self._each[s.name]:
                    want = self.enabled(s.name) and self.why_not(s) is None
                    if want and not s.running:
                        self._start(s)
                    elif not want and s.running:
                        self._stop(s)

    def _start(self, s: Service) -> None:
        try:
            s.start()
            self._errors.pop(s.name, None)
        except Exception as e:
            log.exception("service %s failed to start", s.name)
            self._errors[s.name] = str(e)
            try:
                s.stop()
            except Exception:
                pass

    def _stop(self, s: Service) -> None:
        try:
            s.stop()
        except Exception as e:
            log.exception("service %s failed to stop", s.name)
            self._errors[s.name] = str(e)

    # ------------------------------------------------------------ actions

    def why_action_off(self, action: str) -> str | None:
        """Why a service's action is not offered now (its actions_off()), if one says so."""
        for s in self._services.values():
            off = getattr(s, "actions_off", None)
            if not callable(off):
                continue
            try:
                if action in off():
                    return f"the {s.name} service is off"
            except Exception:
                log.exception("service %s: its actions_off failed", s.name)
        return None

    def actions(self, hotkey_only: bool = False) -> dict[str, Action]:
        """The core's actions, and those every service offers (its actions() method). Those only a
        hotkey may run are left out, unless asked for: whoever lists or runs actions for the
        network or a language model gets them from here."""
        out = {n: replace(a, group="CyanManager") for n, a in default_actions().items()}
        try:
            out.update({a.name: replace(a, group="Devices") for a in self.cm.devices.actions()})
        except Exception:
            log.exception("the devices' actions failed")
        for s in self._services.values():
            offer = getattr(type(s), "actions", None)
            if not callable(offer):
                continue
            try:
                for a in offer(s):
                    out[a.name] = replace(a, group=a.group or s.name)
            except Exception:
                log.exception("service %s: its actions failed", s.name)
        return out if hotkey_only else {n: a for n, a in out.items() if not a.hotkey_only}

    def run_action(self, name: str, args: dict | None = None) -> Any:
        a = self.actions().get(name)
        if a is None:
            raise ValueError(f"no action {name!r} in this version")
        self.touch()
        return a.run(self.cm, a.check(args or {}))

    def try_action(self, name: str, args: dict | None = None) -> bool:
        """run_action, for one service using another's: False (logged) if it is not there or fails."""
        try:
            self.run_action(name, args)
            return True
        except Exception as e:
            log.info("%s: %s", name, e)
            return False

    # ------------------------------------------------------------ settings

    @staticmethod
    def _params(s: Service) -> tuple[Param, ...]:
        return tuple(getattr(s, "settings", ()) or ())

    def settings(self, name: str) -> dict[str, Any]:
        """A service's settings: the profile's, else each one's default."""
        params = self._params(self.get(name))
        saved = self.cm.store.get_services().get(name, {}).get("settings") or {}
        out = {}
        for p in params:
            try:
                out[p.name] = p.convert(saved[p.name]) if saved.get(p.name) is not None else p.default
            except ValueError:
                out[p.name] = p.default
        return out

    @staticmethod
    def _options(s: Service, key: str) -> list[dict] | None:
        """What a setting may be set to now, if the service knows ({"value", "label"}: the
        screens connected, the audio outputs...); None to type it."""
        offer = getattr(s, "options", None)
        if not callable(offer):
            return None
        try:
            return offer(key)
        except Exception:
            log.exception("service %s: options of %s failed", s.name, key)
            return None

    def set_settings(self, name: str, values: dict) -> dict[str, Any]:
        """Change some of a service's settings; a running service restarts with them."""
        params = {p.name: p for p in self._params(self.get(name))}
        new = self.settings(name)
        for k, v in values.items():
            if k not in params:
                raise ValueError(f"{name} has no setting {k!r}")
            new[k] = params[k].convert(v)
        self.cm.store.set_service(name, settings=new)
        s = self.get(name)
        if s.running and getattr(s, "restart_on_settings", True):
            self.restart(name)
        return new

    # ------------------------------------------------------------ the page's side

    def set_enabled(self, name: str, enabled: bool) -> None:
        """Turn a service on or off in the profile (it starts or stops at once)."""
        self.get(name)
        self.cm.store.set_service(name, enabled=enabled)
        self.reconcile()

    def restart(self, name: str) -> None:
        s = self.get(name)
        with self._lock, self._each[name]:
            self._stop(s)
            if self._active and self.enabled(name) and self.why_not(s) is None:
                self._start(s)

    def all(self) -> list[Service]:
        return list(self._services.values())

    def status(self, s: Service, absent: list[str], why: str | None) -> tuple[str, str]:
        """(one of STATUSES, the error that goes with it)."""
        error = self._errors.get(s.name, "")
        if s.name in self._installing:
            return "installing", ""
        if absent:
            return ("install_failed" if error.startswith("install failed") else "not_installed"), error
        if why:
            return ("install_failed" if error.startswith("install failed") else "unavailable"), error
        state = getattr(s, "phase", State.RUNNING if s.running else State.STOPPED)
        if state == State.FAILED or (error and not s.running):
            return State.FAILED.value, error or getattr(s, "error", "") or "failed"
        return State(state).value, error

    def describe(self) -> list[dict]:
        out = []
        for s in self._services.values():
            absent = deps.missing(getattr(s, "requirements", None))
            why = ("not installed: " + ", ".join(absent)) if absent else s.available
            status, error = self.status(s, absent, why)
            out.append({"name": s.name, "description": s.description, "enabled": self.enabled(s.name),
                        "status": status, "running": s.running, "available": why is None, "why": why or "",
                        "missing": absent,
                        "installable": self.installable(s), "installing": s.name in self._installing,
                        "log": s.name in self._logs,
                        "page": getattr(s, "page", None),      # a page of its own, while it runs
                        "thumbnail": self.thumbnail(s.name) is not None,
                        "error": error,
                        "settings": [{**p.to_dict(), "value": v, "options": self._options(s, p.name)}
                                     for p, v in zip(self._params(s), self.settings(s.name).values())]})
        return out
