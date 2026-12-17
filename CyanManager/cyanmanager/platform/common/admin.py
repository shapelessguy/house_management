"""The admin helper: a second process of CyanManager's own code with administrator rights,
asked for once when CyanManager starts, always (UAC on Windows, polkit on Linux), that does on its
behalf what needs those rights. CyanManager itself keeps running as the user.

CyanManager listens on a local pipe (a socket on Linux) with a random key; the helper,
started elevated with the pipe's address and the key, connects to it and does what comes
down it: the platform's own functions, called by name (`serve`). The password is the OS's
business: CyanManager never sees it.

The OS asks only when it starts: then it starts any program marked "as administrator"
(and does the rest) without asking again, until CyanManager stops. If it did not start
(the prompt refused), what needs it fails, saying so: it is not asked for again meanwhile.

The OS always asks when the helper starts: there is no way to skip that prompt.

Whether it starts with CyanManager is the user's choice, remembered on this PC (the tray's
"Start as administrator", core/manager.py): without it, what it would do is done by
CyanManager itself, as the user (`Forwarded`), and no program runs as administrator
(`AdminLauncher` refuses).

A program runs as administrator only if what it runs is registered: the platform's
registry (`AdminRegistry`), that only an administrator can write, lists the commands
allowed. Saving an application whose run as administrator is new or changed registers
it: the OS asks for the password then (`AdminLauncher.register`). The helper refuses
anything else (`guarded`), whoever asks it: a program running as the user can reach
CyanManager, but cannot add to what is registered without the password.

On Linux no helper: a launcher that only root can change does the same checking, each
time, without a prompt (linux_kde/admin.py); the password is asked only on registering.

Each platform says what goes through it (`Forwarded`, `AdminLauncher`), how the helper
is started elevated (`spawn`), what a launch runs (its launcher's `resolve`/`start`) and
where the registry is.
"""
from __future__ import annotations

import hashlib
import logging
import os
import secrets
import threading
import time
from multiprocessing.connection import Client, Connection, Listener
from pathlib import Path
from typing import Any, Callable, Iterable, Protocol

from dataclasses import replace

from cyanmanager.core.models import LaunchSpec

log = logging.getLogger(__name__)

ROOT = str(Path(__file__).resolve().parents[3])     # the folder that holds the cyanmanager package

# what the elevated interpreter runs: the package from where it is (the environment of a
# program started elevated is not the user's), then the platform's helper module
BOOT = ("import sys; sys.path.insert(0, sys.argv[1]); import importlib; "
        "importlib.import_module(sys.argv[2]).helper_main(sys.argv[3], sys.argv[4])")

# Starts the interpreter elevated with these arguments; returns a check that says why the
# start has certainly failed (the prompt refused...), or None while it may still connect.
Spawn = Callable[[list[str]], Callable[[], "str | None"]]


class AdminHelper:
    WAIT = 120.0        # seconds to answer the OS's prompt

    def __init__(self, module: str, spawn: Spawn):
        """module: the platform's helper module (with helper_main)."""
        self.module = module
        self._spawn = spawn
        self._conn: Connection | None = None
        self._lock = threading.Lock()           # one call at a time on the pipe
        self.error = ""     # why it is not running, when it did not start

    @property
    def running(self) -> bool:
        return self._conn is not None

    def start(self) -> None:
        """Start it (the OS asks for the password). Raises if it did not start: refused, or
        not answered in time."""
        if self._conn is not None:
            raise RuntimeError("the admin helper is already running")
        key = secrets.token_bytes(32)
        listener = Listener(authkey=key)
        try:
            check = self._spawn(["-c", BOOT, ROOT, self.module, str(listener.address), key.hex()])
            conn = self._accept(listener, key, check)
        except Exception as e:
            self.error = str(e)
            raise
        finally:
            listener.close()
        with self._lock:
            self._conn, self.error = conn, ""
        log.info("admin helper running")

    def _accept(self, listener: Listener, key: bytes, check: Callable[[], str | None]) -> Connection:
        box: dict[str, Any] = {}

        def accept():
            try:
                box["conn"] = listener.accept()
            except Exception as e:
                box["error"] = e
        t = threading.Thread(target=accept, name="admin helper accept", daemon=True)
        t.start()
        end = time.monotonic() + self.WAIT
        while True:
            t.join(0.2)
            if not t.is_alive():
                break
            why = check() or (f"no answer in {self.WAIT:.0f} s" if time.monotonic() > end else None)
            if why:
                try:                                    # accept() has no timeout: woken by connecting
                    Client(listener.address, authkey=key).close()
                except Exception:
                    pass
                t.join(5)
                if "conn" in box:
                    box["conn"].close()
                raise RuntimeError(f"the admin helper did not start: {why}")
        if "error" in box:
            raise RuntimeError(f"the admin helper did not start: {box['error']}")
        return box["conn"]

    def call(self, name: str, *args, **kwargs) -> Any:
        """The platform's function `name`, run in the helper; raises what it raised (as a
        RuntimeError with its message)."""
        with self._lock:
            if self._conn is None:
                raise RuntimeError("the admin helper is not running" + (f" ({self.error})" if self.error else ""))
            try:
                self._conn.send((name, args, kwargs))
                ok, value = self._conn.recv()
            except (EOFError, OSError) as e:
                self._conn.close()
                self._conn, self.error = None, f"it ended ({e or 'closed'})"
                raise RuntimeError(f"the admin helper {self.error}") from None
        if not ok:
            raise RuntimeError(value)
        return value

    def stop(self) -> None:
        """It ends as soon as its pipe closes."""
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn, self.error = None, "stopped"


def without_admin(helper: Any) -> bool:
    """Whether CyanManager runs without its helper (not started: the user's choice, the prompt
    refused...). A helper that is no AdminHelper (Linux's pkexec) is always there."""
    return not getattr(helper, "running", True)


class Forwarded:
    """`local` as it is, but these of its methods are run by the helper while it runs; without
    it, by `local` itself, as the user (Windows: a window of a program run as administrator
    then does not move)."""

    def __init__(self, local: Any, helper: AdminHelper, methods: Iterable[str]):
        self._local, self._helper, self._methods = local, helper, frozenset(methods)

    def __getattr__(self, name: str) -> Any:
        if name in self._methods:
            def call(*args, **kwargs):
                if without_admin(self._helper):
                    return getattr(self._local, name)(*args, **kwargs)
                return self._helper.call(name, *args, **kwargs)
            return call
        return getattr(self._local, name)


class AdminRegistry(Protocol):
    """What may run as administrator, where only an administrator can write it:
    [{"app": the application's name, for whoever reads it, "run": what its launcher's
    resolve() gave}]."""

    def read(self) -> list[dict]:
        """As registered; raises if it is not safe to trust (writable by the user)."""
        ...

    def write(self, commands: list[dict]) -> None:
        """Replace it, as administrator: the OS asks for the password. Raises if refused."""
        ...


class ResolvingLauncher(Protocol):
    """A platform's launcher, as the admin parts need it."""

    def launch(self, spec: LaunchSpec) -> None: ...

    def resolve(self, spec: LaunchSpec) -> dict:
        """What running `spec` as administrator runs, fully: the same on the user's side
        and the helper's (JSON). Raises if it cannot be run."""
        ...

    def start(self, run: dict) -> None:
        """Run a resolve()d command as administrator (in the helper)."""
        ...


def registered(commands: list[dict], run: dict) -> bool:
    return any(c.get("run") == run for c in commands)


def fingerprints(paths: Iterable[str], protected: Callable[[str], bool]) -> dict[str, str]:
    """The files among `paths` that the user could change (not `protected`), by their real
    path, with the SHA-256 of what is in them: a program or script registered as it was,
    not as it may become."""
    out = {}
    for p in paths:
        if not (isinstance(p, str) and os.path.isabs(p) and os.path.isfile(p)):
            continue
        real = os.path.realpath(p)
        if protected(real):
            continue
        h = hashlib.sha256()
        with open(real, "rb") as f:
            for block in iter(lambda: f.read(1 << 20), b""):
                h.update(block)
        out[real] = h.hexdigest()
    return out


class AdminLauncher:
    """Programs as administrator through the helper, the others as the user."""

    def __init__(self, local: Any, helper: Any, registry: AdminRegistry | None = None):
        """helper: what runs them, by call("launch", spec) (an AdminHelper...)."""
        self.local, self.helper, self.registry = local, helper, registry

    def launch(self, spec: LaunchSpec) -> Any:
        """The started process when it runs as the user (the local launcher's), else None."""
        if spec.elevated:
            if without_admin(self.helper):
                what = " ".join(spec.command[:1]) or spec.entry or "it"
                why = getattr(self.helper, "error", "")
                raise RuntimeError(f"{what}: not started: it runs as administrator, and CyanManager is running without "
                                   "administrator rights (the tray: Start as administrator)" + (f" ({why})" if why else ""))
            self.helper.call("launch", spec)
            return None
        return self.local.launch(spec)

    def register(self, name: str, spec: LaunchSpec | None, keep: Iterable[LaunchSpec] = ()) -> bool:
        """Before `name` is saved with `spec` (None: removed), bring the registry in line, the
        OS asking for the password if it changes (raises if refused): `spec`, if it runs as
        administrator, is registered; whatever no application uses any more goes at once
        (unticked, changed, removed). `keep`: every profile's other programs to run as
        administrator. Returns whether it asked."""
        if self.registry is None:
            return False
        run = self.local.resolve(spec) if spec is not None and spec.elevated and not spec.empty else None
        current = self.registry.read()
        still = [] if run is None else [run]
        for other in keep:
            try:
                still.append(self.local.resolve(replace(other, elevated=True)))
            except Exception:       # not installed any more...: its registration goes
                pass
        want, seen = [], []
        for c in current:
            if c.get("run") in still and c.get("run") not in seen:
                seen.append(c["run"])
                want.append(c)
        if run is not None and run not in seen:
            want.append({"app": name, "run": run})
        needs_install = run is not None and not getattr(self.registry, "up_to_date", lambda: True)()
        if want == current and not needs_install:
            return False
        self.registry.write(want)
        log.info("admin registry: %s", "registered " + name if run is not None and run not in [c.get("run") for c in current]
                 else f"{len(current) - len(want)} no longer used removed")
        return True


# ---------------------------------------------------------------- in the helper


def guarded(launcher: ResolvingLauncher, registry: AdminRegistry) -> Callable[[LaunchSpec], None]:
    """The helper's launch: anything asked of it runs as administrator, and only if it is
    registered, as it is now (a program file changed since is not)."""
    def launch(spec: LaunchSpec) -> None:
        run = launcher.resolve(replace(spec, elevated=True))
        commands = registry.read()
        if not registered(commands, run):
            what = (run.get("argv") or [run.get("file", "it")])[0]
            same = [c for c in commands if {**c.get("run", {}), "files": None} == {**run, "files": None}]
            why = "it changed since it was registered" if same else "not registered to run as administrator"
            raise RuntimeError(f"{what}: {why} (save the application in CyanManager's page: the password registers it)")
        launcher.start(run)
    return launch


def serve(address: str, key: str, handlers: dict[str, Callable], launch: Callable[[LaunchSpec], None]) -> None:
    """The helper's life: connect to CyanManager, then do what it asks until it closes the
    pipe. handlers: the functions it may call by name; launch: starts a program as
    administrator."""
    conn = Client(address, authkey=bytes.fromhex(key))
    table = {**handlers, "launch": launch}
    while True:
        try:
            name, args, kwargs = conn.recv()
        except (EOFError, OSError):
            return
        try:
            if name not in table:
                raise KeyError(f"the admin helper does not do {name!r}")
            reply = (True, table[name](*args, **kwargs))
        except Exception as e:
            reply = (False, str(e) or type(e).__name__)
        conn.send(reply)
