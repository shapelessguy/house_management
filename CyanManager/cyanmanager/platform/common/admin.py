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

Each platform says what goes through it (`Forwarded`, `AdminLauncher`) and how the helper
is started elevated (`spawn`).
"""
from __future__ import annotations

import logging
import secrets
import threading
import time
from multiprocessing.connection import Client, Connection, Listener
from pathlib import Path
from typing import Any, Callable, Iterable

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

    def __init__(self, module: str, spawn: Spawn, set_prompt: Callable[[bool], str] | None = None):
        """module: the platform's helper module (with helper_main); set_prompt: whether
        starting it asks for the password (the platform's way to skip the prompt)."""
        self.module = module
        self._spawn = spawn
        self._set_prompt = set_prompt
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

    def set_prompt(self, on: bool) -> str:
        """Whether its start asks for the password from now on (the OS asks once to change it)."""
        if self._set_prompt is None:
            raise RuntimeError("this platform cannot start the admin helper without its prompt")
        return self._set_prompt(on)

    def stop(self) -> None:
        """It ends as soon as its pipe closes."""
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn, self.error = None, "stopped"


class Forwarded:
    """`local` as it is, but these of its methods are run by the helper."""

    def __init__(self, local: Any, helper: AdminHelper, methods: Iterable[str]):
        self._local, self._helper, self._methods = local, helper, frozenset(methods)

    def __getattr__(self, name: str) -> Any:
        if name in self._methods:
            return lambda *args, **kwargs: self._helper.call(name, *args, **kwargs)
        return getattr(self._local, name)


class AdminLauncher:
    """Programs as administrator through the helper, the others as the user."""

    def __init__(self, local: Any, helper: AdminHelper):
        self.local, self.helper = local, helper

    def launch(self, spec: LaunchSpec) -> None:
        if spec.elevated:
            self.helper.call("launch", spec)
        else:
            self.local.launch(spec)


# ---------------------------------------------------------------- in the helper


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
