"""Functions that run by themselves: for each function of the profile with a trigger on this
OS (FunctionDefinition.trigger), its script runs in a Python process of its own
(trigger_runner.py) for as long as CyanManager runs; when its check() says so, the
function's command runs, and polling starts again once that has ended.

Started and stopped with the services (api/server.py). Follows the profile: a function
saved, removed, renamed, a profile switched, a script file changed, and its runner is
started again. A runner that dies, or a script that cannot run (no check()...), is tried
again every RETRY seconds.
"""
from __future__ import annotations

import collections
import json
import logging
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from cyanmanager.core.models import TriggerSpec

if TYPE_CHECKING:
    from cyanmanager.core.manager import CyanManager

log = logging.getLogger(__name__)

RUNNER = Path(__file__).with_name("trigger_runner.py")
RETRY = 10.0          # seconds before a runner that ended is started again
LOOK_EVERY = 5.0      # seconds between looks at the scripts' files (changed: restarted)
LOG_LINES = 200


def _mtime(path: str) -> float | None:
    try:
        return os.stat(path).st_mtime
    except OSError:
        return None


class _Trigger:
    """One function's runner, and a thread that answers it."""

    def __init__(self, triggers: "Triggers", name: str, spec: TriggerSpec):
        self.triggers, self.name, self.spec = triggers, name, spec
        self.mtime = _mtime(spec.script)
        self.state = "starting"        # starting, polling, running (the function), retrying, stopped
        self.error = ""                # the last problem (cleared when it runs again)
        self.last_fired: float | None = None
        self.fired = 0
        self.log: collections.deque[str] = collections.deque(maxlen=LOG_LINES)
        self._stop = threading.Event()
        self._proc: subprocess.Popen | None = None
        self._thread = threading.Thread(target=self._work, name=f"trigger {name}", daemon=True)
        self._thread.start()

    # ------------------------------------------------------------ lifecycle

    def stop(self) -> None:
        self._stop.set()
        p = self._proc
        if p is not None:
            try:
                p.stdin.close()            # the runner ends when its stdin closes
            except Exception:
                pass
            try:
                p.wait(2)
            except subprocess.TimeoutExpired:
                p.kill()
        self._thread.join(5)
        self.state = "stopped"

    def describe(self) -> dict:
        return {"script": self.spec.script, "interval": self.spec.interval, "state": self.state,
                "error": self.error, "last_fired": self.last_fired, "fired": self.fired}

    def _note(self, line: str) -> None:
        self.log.append(time.strftime("%H:%M:%S ") + line.rstrip("\n"))

    # ------------------------------------------------------------ the runner

    def _work(self) -> None:
        while not self._stop.is_set():
            why = self._run_once()
            if self._stop.is_set():
                break
            self.state, self.error = "retrying", why
            self._note(f"[cyanmanager] {why}; trying again in {RETRY:g} s")
            log.warning("trigger %s: %s", self.name, why)
            self._stop.wait(RETRY)

    def _run_once(self) -> str:
        """Run the runner until it ends; returns why it ended."""
        self.state = "starting"
        script = self.spec.script
        folder = os.path.dirname(os.path.abspath(script))
        try:
            self._proc = p = subprocess.Popen(
                [sys.executable, "-u", str(RUNNER), script, repr(self.spec.interval)],
                cwd=folder if os.path.isdir(folder) else None,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, encoding="utf-8", errors="replace", bufsize=1,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except OSError as e:
            return f"could not start Python: {e}"
        threading.Thread(target=self._read_stderr, args=(p,), name=f"trigger {self.name} log", daemon=True).start()
        fatal = ""
        for line in p.stdout:
            try:
                msg = json.loads(line)
            except ValueError:
                self._note(line)
                continue
            if msg.get("ready"):
                self.state, self.error = "polling", ""
                self._note("[cyanmanager] polling")
            elif msg.get("error"):
                self.error = msg["error"]
            elif msg.get("fatal"):
                fatal = msg["fatal"]
            elif msg.get("fire"):
                self._fire()
                if self._stop.is_set():
                    break
                try:
                    p.stdin.write("go\n")
                    p.stdin.flush()
                except (OSError, ValueError):
                    break
                self.state = "polling"
        code = p.wait()
        self._proc = None
        return fatal or f"its script stopped (exit code {code})"

    def _read_stderr(self, p: subprocess.Popen) -> None:
        for line in p.stderr:
            self._note(line)

    def _fire(self) -> None:
        """Run the function, and wait for it to end when that can be known."""
        self.state, self.last_fired = "running", time.time()
        self.fired += 1
        self._note("[cyanmanager] check() said yes: running the function")
        try:
            _spec, proc = self.triggers.cm.start_function(self.name)
        except Exception as e:
            self.error = f"could not run it: {e}"
            self._note(f"[cyanmanager] {self.error}")
            log.warning("trigger %s: %s", self.name, self.error)
            return
        if proc is None:              # an installed entry, as administrator...: not followed
            self._note("[cyanmanager] started (its end cannot be followed)")
            return
        while not self._stop.is_set():
            try:
                code = proc.wait(1)
            except subprocess.TimeoutExpired:
                continue
            self._note(f"[cyanmanager] the function ended (exit code {code})")
            return


class Triggers:
    def __init__(self, cm: "CyanManager"):
        self.cm = cm
        self._lock = threading.Lock()
        self._running = False
        self._by_name: dict[str, _Trigger] = {}
        self._changed = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def running(self) -> bool:
        return self._running

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self.cm.store.subscribe(self._changed.set)
        self.sync()
        self._thread = threading.Thread(target=self._work, name="triggers", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        if not self._running:
            return
        self._running = False
        self.cm.store.unsubscribe(self._changed.set)
        self._changed.set()
        if self._thread is not None:
            self._thread.join(5)
        with self._lock:
            triggers, self._by_name = list(self._by_name.values()), {}
        for t in triggers:
            t.stop()

    def _work(self) -> None:
        while self._running:
            self._changed.wait(LOOK_EVERY)
            self._changed.clear()
            if not self._running:
                break
            try:
                self.sync()
            except Exception:
                log.exception("triggers: sync failed")

    def wanted(self) -> dict[str, TriggerSpec]:
        key = self.cm.platform.key
        out = {}
        for fn in self.cm.store.list_functions():
            t = fn.trigger_on(key)
            if t is not None:
                out[fn.name] = t
        return out

    def sync(self) -> None:
        """Runners for the profile's triggers as they are now: the others stopped."""
        if not self._running:
            return
        want = self.wanted()
        with self._lock:
            gone = [t for n, t in self._by_name.items()
                    if want.get(n) != t.spec or _mtime(t.spec.script) != t.mtime]
            for t in gone:
                del self._by_name[t.name]
        for t in gone:
            t.stop()
        with self._lock:
            for name, spec in want.items():
                if name not in self._by_name and self._running:
                    self._by_name[name] = _Trigger(self, name, spec)

    def describe(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            return {n: t.describe() for n, t in self._by_name.items()}

    def log(self, name: str) -> str | None:
        with self._lock:
            t = self._by_name.get(name)
        return None if t is None else "\n".join(t.log)
