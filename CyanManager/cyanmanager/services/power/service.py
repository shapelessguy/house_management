"""Power (was Start&Shutdown): the old CyanManager's start and end of the day.

- At start (CyanManager's, once: not again on a profile switch or a change of its settings):
  the screens and the desk lights on (TURN_ON_MONITORS: the screens whose role in Devices is
  desk; every one if none is), and, if set, the profile's start-up
  applications started and put in place (STARTUP).
- While running, every 2 s: the pointer moving (or a key, the page, the phone: any action)
  is someone at the PC. Within the idle window ("Idle from".."Idle to"), nobody for
  "Idle for (min)" does "When idle" (shut down, restart or sleep), in a minute that any
  movement cancels; or "Lower volume": one level down then, and one more every
  FADE_EVERY, down to 0, then the idle wait starts over. The volume changed by anyone
  else (the Volume service's change events, while it runs) counts as someone there, as
  the pointer moving. Outside it, "Mouse Jiggle" nudges the pointer after a minute
  of nobody, so the PC does not lock or sleep (not at the lock screen, as the old one).
- Before "When idle" (and the TV off) a "still there?" window on every screen (prompt/), for
  IDLE_PROMPT: anyone there closes it, and nothing is done; nobody, the TV off (if its service
  sees it on) and "When idle" done. Not asked again until someone is back.
- When CyanManager ends (quit, restart, the session's end): the mousepad's and motherboard's
  lights, the desk's strips off, then the TV (if its service runs); at the session's end
  Screen 1 primary again too (core/devices.py service's), and the lights on again if the
  end is called off. Once: the session's end is followed by CyanManager's own.

The pointer, the screens' power, the shutdown (restart, sleep) and the session's end are the platform's
("Power" backend); the lights are the CyanHouse and Lights services', reached by their
actions, so this works, with less, without them.
"""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, time as dtime
from typing import TYPE_CHECKING

from cyanmanager.core.actions import Action, Param
from ..base import BaseService

if TYPE_CHECKING:
    from ..ports import InputBackend
    from .port import PowerBackend

NAME = "Power"
IDLE_ACTIONS = ("Nothing", "Lower volume", "Shutdown", "Restart", "Sleep")
log = logging.getLogger(__name__)
COUNTDOWN = 60          # seconds between announcing the idle action and doing it
JIGGLE_AFTER = 60       # seconds of nobody before the pointer is nudged
FADE_EVERY = 600        # seconds between two levels down of "Lower volume"
SESSION_END_TIMEOUT = 3  # the OS gives an application only a few seconds at the session's end
PROMPT_EVERY = 0.2       # s between two ticks while it is up (else loop_every)
IDLE_PROMPT = 180        # s the "still there?" window waits before "When idle" and the TV off
TV_OFF_TIMEOUT = 1.5     # after the lights: within logind's 5 s for a delay inhibitor


def _hm(text: str) -> dtime:
    h, m = (int(x) for x in text.split(":"))
    return dtime(h, m)


def in_window(now: dtime, start: dtime, end: dtime) -> bool:
    """start..end, across midnight if end is before start."""
    return start <= now <= end if start <= end else (now >= start or now <= end)


class PowerService(BaseService):
    name = NAME
    description = "Screens and lights on/off; shut down, restart or sleep when idle."
    default_enabled = True
    loop_every = 2.0
    restart_on_settings = False      # read as it goes: a change must not run the start (screens, lights) again
    settings = (
        Param("When idle", "string", "what the PC does when nobody is there, within the window",
              default="Nothing", choices=IDLE_ACTIONS),
        Param("Idle for (min)", "number", "minutes of nobody at the PC before it does it", default=120),
        Param("Idle from", "time", "the window's start", default="02:00"),
        Param("Idle to", "time", "the window's end", default="08:00"),
        Param("Startup apps", "boolean", "start the profile's start-up applications when CyanManager starts",
              default=False),
        Param("Mouse Jiggle", "boolean", "nudge the pointer when nobody is there, outside the idle window",
              default=False),
    )

    def __init__(self, cm, backend: "PowerBackend | None", input: "InputBackend | None" = None):
        super().__init__(cm)
        self.backend = backend
        self.input = input
        self._last_pos: tuple[int, int] | None = None
        self._since = time.time()          # nobody since (within the window)
        self._started_apps = False
        self.shutdown_at: float | None = None   # when the idle action is due (its countdown running)
        self._dark = False                 # the screens and lights turned off by us, not back on yet
        self._lit: bool | None = None      # the lights, as we last left them (None: not known)
        self._turning = threading.Lock()   # one on / off at a time: the ceiling light's "rgb" is a toggle
        self._prompt = None                # that window, while it is up
        self._prompt_at = 0.0
        self._prompt_done = 0.0            # when it last ran out: not asked again until someone is back
        self._going = threading.Lock()     # going_away(): once, the session's end then CyanManager's own
        self._gone = False
        self._started = False              # the start's screens and lights: once, when CyanManager starts
        self._fade_next: float | None = None   # "Lower volume" running: when the next level down is due
        self._own_until = 0.0              # monotonic: volume changes until then are our own step down
        self._fade_from = 0.0              # when it began: anyone there since ends it

    @property
    def available(self) -> str | None:
        return None if self.backend is not None else "no power control on this platform yet"

    # ------------------------------------------------------------ lifecycle

    def on_start(self) -> None:
        self._last_pos, self._since = self.backend.cursor(), time.time()
        try:
            self.backend.watch_session_end(self._session_ending, self._session_kept)
        except Exception:
            log.exception("Power: cannot follow the session's end")
        threading.Thread(target=self._at_start, name="startup", daemon=True).start()

    def on_stop(self) -> None:
        self._prompt_close()
        if self.shutdown_at is not None:
            self._cancel()
        v = self._volume()
        if v is not None and self._volume_event in v.listeners:
            v.listeners.remove(self._volume_event)
        try:
            self.backend.unwatch_session_end()
        except Exception:
            log.exception("Power: unwatch failed")

    def _at_start(self) -> None:
        # not "rgb": a toggle, and at start nobody knows whether the ceiling light is on
        if not self._started:
            self._started = True
            with self._turning:
                self._lights_on(screens=True, top_toggle=False)
        if self.setting("Startup apps") and not self._started_apps:
            self._started_apps = True
            self.startup()

    # ------------------------------------------------------------ the day

    # The old CyanManager's order (turn_on_monitors, shutdown_monitors), tried at length with
    # these lights. Each room command is sent here and now, not queued: queued behind a slow
    # one, TOP_HEART and TOP_RGB went out back to back, and the ceiling light missed the
    # second; the second between them has to be a second at the light.

    def _room(self, topic: str, command: str) -> None:
        try:
            self.cm.services.get("CyanHouse").send(topic, command, wait=True, timeout=2)
        except Exception as e:
            log.info("%s %s: %s", topic, command, e)

    def _screens(self) -> list[dict] | None:
        """The desk's screens (their role in Devices); None: all of them."""
        return self.cm.devices.monitors()

    def _monitors(self, on: bool, targets: list[dict] | None) -> None:
        """targets None: every screen; [] (no desk screen connected): none."""
        if targets is None or targets:
            self.backend.monitors(on, targets)

    def monitors_on(self) -> None:
        with self._turning:
            if self._lit:          # already on (they followed the screens): "rgb" would turn the top off
                self._dark = False
                self._monitors(True, self._screens())
                return
            self._lights_on(screens=True)

    def _lights_on(self, screens: bool, top_toggle: bool = True) -> None:
        # The ceiling light is switched off by "rgb" (a toggle, after "heart" in monitors_off):
        # "heart" alone does not bring it back, "rgb" does; "heart" a second after, as there.
        targets = self._screens() if screens else None    # first: when it fails, nothing changes
        self._dark, self._lit = False, True
        act = self.cm.services.try_action
        if top_toggle:
            self._room("top", "rgb")
        lit = time.monotonic()
        self._room("strips", "on")
        act("TURN_ON_MOTHERBOARD")
        time.sleep(0.1)
        act("TURN_ON_MOUSEPAD")
        if screens:
            self._monitors(True, targets)
        if top_toggle:
            time.sleep(max(0.0, lit + 1 - time.monotonic()))
        self._room("top", "heart")

    def _watch_wake(self) -> None:
        """The screens off, a key or the mouse wakes them -- and the OS keeps that key: on KDE the
        press that wakes the screens never reaches the hotkeys. So the lights follow the screens:
        on again as soon as the screens are."""
        seen_off = False           # just after "off" they may still say on: a wake is on after off
        while self._dark and self._running:
            if self.sleep(0.5):
                return
            on = self.backend.monitors_on()
            seen_off = seen_off or on is False
            if seen_off and on:
                with self._turning:
                    if self._dark:          # not already back on by TURN_ON_MONITORS meanwhile
                        log.warning("Power: the screens woke up, lights on")
                        self._lights_on(screens=False)
                return

    def monitors_off(self) -> None:
        with self._turning:
            self._monitors_off()

    def _monitors_off(self) -> None:
        targets = self._screens()  # first: when it fails, the lights stay as they are
        if self._lit is False:     # the lights are off already: "rgb" again would turn the top on
            self._monitors(False, targets)
            return
        self._lit = False
        act = self.cm.services.try_action
        act("TURN_OFF_MOUSEPAD")
        act("TURN_OFF_MOTHERBOARD")
        self._room("strips", "off")
        self._monitors(False, targets)
        self._room("top", "heart")
        time.sleep(1)
        self._room("top", "rgb")
        act("TURN_OFF_MOUSEPAD")
        # every screen in standby: the key that wakes them never reaches the hotkeys (KDE keeps
        # it), so the lights follow the screens. Some screens: off by themselves, the key goes through.
        if targets is None and self.backend.monitors_on() is not None:
            self._dark = True
            threading.Thread(target=self._watch_wake, name="screens wake", daemon=True).start()

    def startup(self) -> list[str]:
        """Start the profile's start-up applications that are not running (each is put in
        place when its window shows)."""
        started = []
        for app in self.cm.store.list_apps():
            if not app.startup_on(self.cm.platform.key):
                continue
            try:
                self.cm.start_app(app.name)
                started.append(app.name)
            except Exception as e:
                log.info("startup %s: %s", app.name, e)
        return started

    # ------------------------------------------------------------ nobody there

    def _typed(self) -> bool:
        """Any input (keys too) since the last tick, if the OS can say."""
        idle = getattr(self.backend, "input_idle", lambda: None)()
        return idle is not None and idle < self.loop_every + 0.5

    def _moved(self) -> bool:
        pos = self.backend.cursor()
        if pos is not None and pos != self._last_pos:
            self._last_pos = pos
            return True
        return False

    def tick(self) -> None:
        now = time.time()
        s = self.cm.services.settings(self.name)
        window = in_window(datetime.now().time(), _hm(s["Idle from"]), _hm(s["Idle to"]))
        v = self._volume()
        if v is not None and self._volume_event not in v.listeners:   # its changes: someone there
            v.listeners.append(self._volume_event)
        if self._moved() or (window and self._typed()):
            self.cm.services.touch()
            self._since = now
        elif not window:
            self._since = now
            # not while the screens are off by us, nor at the lock screen (it would keep it lit), as the old one
            if s["Mouse Jiggle"] and not self._dark and self.input is not None \
                    and now - self.cm.services.last_interaction > JIGGLE_AFTER and not self.backend.session_locked():
                self.input.move(1, 0)
                self.input.move(-1, 0)
        else:
            self._since = max(self._since, self.cm.services.last_interaction)
        if self._fade_next is not None:
            self._fading(now)
        elif self._prompt is not None:
            self._asking(now, s["When idle"])
        elif window and now - self._since > 60 * float(s["Idle for (min)"]) and self._since > self._prompt_done:
            self._ask(now, s["When idle"])

    # ------------------------------------------------------------ still there?

    def _ask(self, now: float, action: str) -> None:
        from .prompt import PromptProcess
        what = "the TV off" + ("" if action == "Nothing" else f", {action.lower()}")
        log.warning("Power: nobody at the PC: asking before %s", what)
        self._prompt_at = now
        self._prompt = PromptProcess("Still there?", (action if action != "Nothing" else "TV off") + "\n{left}",
                                     IDLE_PROMPT)
        self.loop_every = PROMPT_EVERY         # the mouse looked at often: it goes as soon as it moves

    def _asking(self, now: float, action: str) -> None:
        if self._since > self._prompt_at:       # someone there (tick saw the mouse, an action...)
            self._prompt_close()
            return
        if now - self._prompt_at < IDLE_PROMPT:
            return
        self._prompt_close()
        self._prompt_done = now
        self._tv_off()
        if action == "Lower volume":
            self._fade_next = self._fade_from = now
            self._fading(now)
        elif action != "Nothing":
            self._idle(action.casefold())
            self._since = time.time()

    def _prompt_close(self) -> None:
        prompt, self._prompt = self._prompt, None
        if prompt is not None:
            prompt.close()
            self.loop_every = type(self).loop_every

    # ------------------------------------------------------------ lower the volume

    def _volume(self):
        try:
            v = self.cm.services.get("Volume")
        except KeyError:
            return None
        return v if getattr(v, "backend", None) is not None else None

    def _volume_event(self, os_level: float, muted: bool) -> None:
        """The volume changed (the Volume service says so, from the OS's events): someone there,
        unless it is our own step down."""
        if time.monotonic() >= self._own_until:
            self.cm.services.touch()

    def _fade_stop(self, why: str) -> None:
        log.warning("Power: volume lowering stopped (%s)", why)
        self._fade_next = None
        self._since = time.time()          # the idle wait starts over

    def _fading(self, now: float) -> None:
        """One level down when due, down to 0; anyone there (the volume changed too) stops it."""
        if self.cm.services.last_interaction > self._fade_from:
            return self._fade_stop("someone is there")
        if now < self._fade_next:
            return
        v = self._volume()
        try:
            if v is None or v.current() == 0:       # nothing to lower: not even the symbol shown
                return self._fade_stop("nothing to lower")
            self._own_until = time.monotonic() + 2   # its events come a moment later
            n = v.down()
            self._own_until = time.monotonic() + 2
        except Exception:
            log.exception("Power: cannot lower the volume")
            return self._fade_stop("volume failed")
        log.warning("Power: nobody there, volume down to %s", n)
        if n <= 0:
            self._fade_stop("at 0")
        else:
            self._fade_next = now + FADE_EVERY

    def _idle(self, action: str) -> None:
        """shutdown, restart or sleep, in COUNTDOWN s unless someone shows up."""
        log.warning("Power: nobody for long, %s in %s s", action, COUNTDOWN)
        started = time.time()
        self.backend.schedule_power(action, COUNTDOWN)
        self.shutdown_at = started + COUNTDOWN
        while time.time() - started < COUNTDOWN - 1:
            if self.sleep(1):
                return                       # on_stop cancels it
            if self._moved() or self.cm.services.last_interaction > started:
                self._cancel()
                return

    def _cancel(self) -> None:
        self.shutdown_at = None
        try:
            self.backend.cancel_power()
            log.warning("Power: idle action cancelled")
        except Exception:
            log.exception("Power: cancel failed")

    # ------------------------------------------------------------ the session's end

    def _all(self, jobs, timeout: float = SESSION_END_TIMEOUT) -> None:
        """Each job on its own thread, all within SESSION_END_TIMEOUT (a dead CyanHouse must
        not hold the session's end)."""
        threads = [threading.Thread(target=j, daemon=True) for j in jobs]
        for t in threads:
            t.start()
        end = time.monotonic() + timeout
        for t in threads:
            t.join(max(0.0, end - time.monotonic()))

    def _strips(self, command: str) -> None:
        try:
            house = self.cm.services.get("CyanHouse")
            house.send("strips", command, wait=True, timeout=2)
        except Exception as e:
            log.info("strips %s: %s", command, e)

    def _pc_lights(self, on: bool) -> None:
        try:
            self.cm.services.get("Lights").lights(on)
        except Exception as e:
            log.info("PC lights: %s", e)

    def _primary_back(self) -> None:
        self.cm.services.try_action("PRIMARY_SCREEN_1")

    def _tv_off(self) -> None:
        try:
            tv = self.cm.services.get("TV")
        except Exception:
            return
        if not tv.running:
            return
        try:
            tv.power_off()
        except Exception as e:
            log.info("TV off: %s", e)

    def going_away(self, why: str, session: bool = False) -> None:
        """The lights off (mousepad, motherboard, desk), then the TV; at the session's end
        Screen 1 primary too. Once until the session's end is called off; a second call
        waits for the first."""
        with self._going:
            if self._gone:
                return
            self._gone = True
            log.warning("%s: lights and TV off", why)
            jobs = [lambda: self._pc_lights(False), lambda: self._strips("off")]
            self._all(jobs + ([self._primary_back] if session else []))
            self._all([self._tv_off], TV_OFF_TIMEOUT)

    def on_exit(self) -> None:
        self.going_away("CyanManager ending")

    def _session_ending(self) -> None:
        self.going_away("Session ending", session=True)

    def _session_kept(self) -> None:
        log.warning("Session end called off: lights on")
        with self._going:
            self._gone = False
        self._all([lambda: self._pc_lights(True), lambda: self._strips("on")])

    # ------------------------------------------------------------ actions

    def actions(self) -> list[Action]:
        if self.backend is None:
            return []
        return [
            Action("TURN_ON_MONITORS", "Turn on the desk's monitors (their role in Devices), with the desk lights.", lambda cm, a: self.monitors_on()),
            Action("SHUTDOWN_MONITORS", "Turn off the desk's monitors (their role in Devices), with the desk lights.", lambda cm, a: self.monitors_off()),
            Action("STARTUP", "Start the start-up applications that are not running.", lambda cm, a: self.startup()),
        ]
