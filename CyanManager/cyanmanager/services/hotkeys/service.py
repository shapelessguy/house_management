"""Hotkeys: which key chord runs which action. The logic is all here; how a chord is
grabbed from the OS (a global-shortcut service, a hook, an external program) is the
platform's "Hotkeys" backend (port.py). The bindings are the profile's "hotkeys" section.

The profile is the truth: on start, and on every change of the profile's hotkeys,
the backend is told to grab exactly the chords of the enabled bindings whose action
exists, and to let go of any other. A press is queued and run on one worker thread,
so the backend's thread never waits for an action, and actions never overlap.
"""
from __future__ import annotations

import logging
import queue
import threading
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from cyanmanager.core.actions import Action
from .keys import Chord, ChordError

if TYPE_CHECKING:
    from cyanmanager.core.manager import CyanManager
    from .port import HotkeyBackend

NAME = "Hotkeys"
SECTION = "hotkeys"

log = logging.getLogger(__name__)


@dataclass
class Binding:
    keys: str                      # "Ctrl+Alt+Num6": kept as written, so a bad one is not lost
    action: str
    args: dict[str, Any] = field(default_factory=dict)
    enabled: bool = True

    def chord(self) -> Chord:
        return Chord.parse(self.keys)

    def to_dict(self) -> dict:
        return {"keys": self.keys, "action": self.action, "args": dict(self.args), "enabled": self.enabled}

    @classmethod
    def from_dict(cls, d: dict) -> "Binding":
        keys = str(d.get("keys", ""))
        try:
            keys = str(Chord.parse(keys))   # written the one way
        except ChordError:
            pass
        return cls(keys=keys, action=str(d.get("action", "")), args=dict(d.get("args") or {}),
                   enabled=bool(d.get("enabled", True)))


# A binding's state, as the page shows it.
ACTIVE, OFF, STOPPED, BAD_KEYS, NO_ACTION, BAD_ARGS, TAKEN = (
    "active", "off", "stopped", "bad_keys", "no_action", "bad_args", "taken")


class HotkeyService:
    """The hotkeys, as a service (services.py): start() grabs the profile's chords."""
    name = NAME
    description = "Global key chords that run actions, also when the page is closed."
    default_enabled = True

    def __init__(self, cm: "CyanManager", backend: "HotkeyBackend | None",
                 actions: dict[str, Action] | None = None):
        self.cm = cm
        self.backend = backend
        self._actions = actions
        self._queue: queue.Queue = queue.Queue()
        self._by_chord: dict[str, list[Binding]] = {}   # chord slug -> bindings to run
        self._grab: dict[str, str | None] = {}          # chord slug -> None if grabbed, else why not
        self._synced: list[dict] | None = None
        self._running = False
        self._thread: threading.Thread | None = None
        self.last: dict | None = None                   # the last press: keys, action, ok/error
        self.error: str | None = None                   # the last sync's failure (the OS refused...)

    @property
    def actions(self) -> dict[str, Action]:
        """The core's actions, and those the other services offer (actions())."""
        if self._actions is not None:
            return self._actions
        return self.cm.services.actions()

    # ------------------------------------------------------------ lifecycle

    @property
    def running(self) -> bool:
        return self._running

    @property
    def available(self) -> str | None:
        return None if self.backend is not None else "no global hotkeys on this platform yet"

    def start(self) -> None:
        if self._running or self.backend is None:
            return
        self._running = True
        self._thread = threading.Thread(target=self._work, name="hotkeys", daemon=True)
        self._thread.start()
        self.cm.store.subscribe(self._store_changed)
        self.sync(wait=True)
        if self.error:
            raise RuntimeError(self.error)

    def stop(self) -> None:
        if not self._running:
            return
        self._running = False
        self.cm.store.unsubscribe(self._store_changed)
        self._queue.put(("stop",))
        if self._thread is not None:
            self._thread.join(5)
        try:
            self.backend.release()
        except Exception:
            log.exception("hotkeys: release failed")
        self._grab, self._by_chord, self._synced = {}, {}, None

    def _store_changed(self) -> None:
        self._queue.put(("sync", None))

    def sync(self, wait: bool = False) -> None:
        """Have the backend grab the profile's chords now (on the worker thread)."""
        if not self._running:
            return
        done = threading.Event() if wait else None
        self._queue.put(("sync", done))
        if done is not None:
            done.wait(10)

    # ------------------------------------------------------------ worker

    def _work(self) -> None:
        while True:
            item = self._queue.get()
            try:
                if item[0] == "stop":
                    return
                if item[0] == "sync":
                    try:
                        self._do_sync()
                        self.error = None
                    except Exception as e:
                        self.error = f"could not register the hotkeys: {e}"
                        raise
                    finally:
                        if item[1] is not None:
                            item[1].set()
                elif item[0] == "press":
                    self._do_press(item[1])
            except Exception:
                log.exception("hotkeys: %s failed", item[0])

    def _wanted(self, bindings: list[Binding]) -> dict[str, list[Binding]]:
        out: dict[str, list[Binding]] = {}
        for b in bindings:
            if not b.enabled or b.action not in self.actions:
                continue
            try:
                chord = b.chord()
                self.actions[b.action].check(b.args)
            except ValueError:
                continue
            out.setdefault(chord.slug, []).append(b)
        return out

    def _do_sync(self) -> None:
        bindings = self.bindings()
        snapshot = [b.to_dict() for b in bindings]
        if snapshot == self._synced:
            return
        wanted = self._wanted(bindings)
        chords = {slug: bs[0].chord() for slug, bs in wanted.items()}
        labels = {slug: ", ".join(b.action for b in bs) for slug, bs in wanted.items()}
        self._grab = dict(self.backend.bind(chords, labels, self._pressed))
        self._by_chord = wanted
        self._synced = snapshot

    def _pressed(self, slug: str) -> None:
        """Called by the backend, from any thread."""
        self._queue.put(("press", slug))

    def _do_press(self, slug: str) -> None:
        for b in self._by_chord.get(slug, []):
            try:
                self.run(b.action, b.args)
                self.last = {"keys": b.keys, "action": b.action, "error": None}
            except Exception as e:
                log.warning("hotkey %s -> %s failed: %s", b.keys, b.action, e)
                self.last = {"keys": b.keys, "action": b.action, "error": str(e)}

    # ------------------------------------------------------------ the page's side

    def add_routes(self, app) -> None:
        from .api import add_routes
        add_routes(app, self)

    def bindings(self) -> list[Binding]:
        return [Binding.from_dict(h) for h in self.cm.store.section(SECTION, []) or [] if isinstance(h, dict)]

    def put_bindings(self, bindings: list[Binding]) -> None:
        self.cm.store.put_section(SECTION, [b.to_dict() for b in bindings])

    def run(self, action: str, args: dict | None = None) -> Any:
        a = self.actions.get(action)
        if a is None:
            raise ValueError(f"no action {action!r} in this version")
        self.cm.services.touch()
        return a.run(self.cm, a.check(args or {}))

    def press(self, keys: str) -> int:
        """Run what a chord is bound to, as if pressed; returns how many bindings ran."""
        slug = Chord.parse(keys).slug
        n = len(self._by_chord.get(slug, []))
        self._pressed(slug)
        return n

    def status(self, b: Binding, actions: dict[str, Action] | None = None) -> tuple[str, str]:
        if not b.enabled:
            return OFF, ""
        try:
            chord = b.chord()
        except ChordError as e:
            return BAD_KEYS, str(e)
        a = (actions if actions is not None else self.actions).get(b.action)
        if a is None:
            return NO_ACTION, f"{b.action} is not in this version yet"
        try:
            a.check(b.args)
        except ValueError as e:
            return BAD_ARGS, str(e)
        if not self._running:
            return STOPPED, "hotkeys are not running" if self.backend else "no hotkeys on this platform"
        why = self._grab.get(chord.slug, "not registered yet")
        return (ACTIVE, "") if why is None else (TAKEN, why)

    def describe(self) -> list[dict]:
        out, actions = [], self.actions          # once: every service is asked for its actions
        for b in self.bindings():
            state, detail = self.status(b, actions)
            out.append({**b.to_dict(), "status": state, "detail": detail})
        return out
