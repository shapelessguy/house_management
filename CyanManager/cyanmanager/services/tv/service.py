"""TV: the Hisense (VIDAA) TV over the network, its state too (on, standby, off).

The TV speaks MQTT over TLS on port 36669, with the client certificate of Hisense's own
remote app (RemoteNOW: client_mobile_android.p12 in its APK) and a token it gives once its
PIN is typed in (TV_PAIR shows the PIN, TV_PIN sends it). All of it is kept on this PC, in
<config folder>/tv/: vidaa_client.pem, vidaa_client.key, tokens.json (not in git).

The state:
  on       the TV answers and shows something (its source: HDMI1...)
  standby  the TV answers, its screen is off (VIDAA's "fake sleep": it wakes over the network)
  off      the port is closed (deep standby, unplugged): only wake-on-LAN or IR wake it
  unknown  the port is open but the TV did not let us in (no certificate, not paired)

The TV says its state when it changes (it does not answer a question for it): one
connection is kept open while the TV answers, and the port is looked at every few seconds.

Turning it on from "off": wake-on-LAN, then, if the TV still does not answer, the IR
remote through CyanHouse (its "power" toggles, which is safe: the TV is known to be off).

Picture mode (TV_PICTURE, TV_PICTURE_STANDARD, TV_PICTURE_FILMMAKER): the TV takes no picture setting over the network, so its quick
settings are walked with the remote's keys: Menu, Right x3 (Picture Mode), then Down (Standard
-> Filmmaker) or Up (back), OK on the energy prompt the first step brings up, OK, then Return x2 to close the menu.
The list wraps, so the walk is relative: the mode is remembered in <config folder>/tv/picture_mode
and is only right while the picture mode is changed nowhere else.

Auto dim: with "Auto dim" ticked, the first time the TV is seen on (for DIM_WAIT seconds) between
"Dim from" and "Dim until" it is set to Filmmaker, and the first time outside them to Standard.
Once each time the window opens or closes: switched by hand afterwards, it stays so until the next.

TV_POWER works without the network too: while this service is off, or the TV
does not let it in ("unknown"), it goes to the IR remote through CyanHouse, as they did
before this service (CyanHouse sends a TV it cannot see as "on"/"standby" to the IR).
"""
from __future__ import annotations

import logging
import socket
import threading
import time
from datetime import datetime

from cyanmanager.core.actions import Action, Param
from ..base import BaseService

NAME = "TV"
log = logging.getLogger(__name__)
PORT = 36669
SLEEP = "fake_sleep_0"
WAKE_WAIT = 20.0        # seconds for the TV to answer after wake-on-LAN, before IR
STATE_WAIT = 10.0       # seconds a new connection may go without the TV's state before it is opened anew
DIM_WAIT = 5.0          # seconds the TV must have been on before auto dim walks its menu (it misses keys right after waking)
KEY_GAP = 0.3           # seconds between the presses of a menu walk (the TV drops keys sent faster)
PICTURE_MODES = ("Standard", "Filmmaker")   # bright, dim: the two picture modes TV_PICTURE switches between


class TvService(BaseService):
    name = NAME
    description = "The Hisense TV over the network: power, its state."
    default_enabled = True
    loop_every = 5.0
    settings = (
        Param("Host", "string", "the TV's address (give it a fixed one in the router)", default="192.168.178.58"),
        Param("MAC", "string", "the TV's MAC address: wake-on-LAN, and the client id it was paired with",
              default="d4:f9:21:c2:53:5a"),
        Param("Picture steps", "integer", "presses of Down from Standard to Filmmaker in the Picture Mode list",
              default=1),
        Param("Auto dim", "boolean", "Filmmaker (dim) within the window, Standard outside it: set once when the TV is on",
              default=True),
        Param("Dim from", "time", "the auto dim window's start", default="00:00"),
        Param("Dim until", "time", "the auto dim window's end", default="06:00"),
    )

    def __init__(self, cm):
        super().__init__(cm)
        self._tv = None
        self._lock = threading.RLock()      # one use of the connection at a time
        self._reachable = False
        self._sources: list[dict] | None = None   # the TV's inputs, asked once a connection while it is on ([]: no answer)
        self.why = ""                       # why it is "unknown"
        self._since = 0.0                   # when the open connection was opened (monotonic)
        self._silent = 0                    # connections in a row that never got a state
        self._auto_mode = None              # the picture mode auto dim wants now (Filmmaker in the window)
        self._auto_done = False             # ... and it was set (or found) since the window last opened or closed
        self._on_since = None               # when the TV was first seen on (monotonic), None while it is not

    @property
    def dir(self):
        return self.cm.platform.config_dir / "tv"

    @property
    def available(self) -> str | None:
        if not (self.dir / "vidaa_client.pem").is_file() or not (self.dir / "vidaa_client.key").is_file():
            return f"put vidaa_client.pem and vidaa_client.key in {self.dir}"
        return None

    # ------------------------------------------------------------ the connection

    def _port_open(self) -> bool:
        try:
            socket.create_connection((self.setting("Host"), PORT), timeout=1.5).close()
            return True
        except OSError:
            return False

    def _client(self):
        from pyvidaa import VidaaTV
        from pyvidaa.config.storage import TokenStorage
        from pyvidaa.protocol import AuthMethod
        return VidaaTV(self.setting("Host"), mac_address=self.setting("MAC"), use_dynamic_auth=True,
                       auth_method=AuthMethod.MODERN, auto_detect_protocol=False,
                       certfile=str(self.dir / "vidaa_client.pem"), keyfile=str(self.dir / "vidaa_client.key"),
                       storage=TokenStorage(self.dir / "tokens.json"), on_state_change=self._changed)

    def _connected(self):
        """The open connection, opened if needed; None if the TV does not let us in."""
        with self._lock:
            if self._tv is not None and self._tv.is_connected:
                return self._tv
            self._close()
            tv = self._client()
            if not tv.connect(timeout=8):
                self.why = "the TV refused the connection (certificate?)"
                return None
            if tv.needs_authentication():
                self.why = "not paired: run TV_PAIR, then TV_PIN with the PIN the TV shows"
            else:
                self.why = ""
            self._tv = tv
            self._since = time.monotonic()
            return tv

    def _close(self) -> None:
        with self._lock:
            if self._tv is not None:
                try:
                    self._tv.disconnect()
                except Exception:
                    pass
                self._tv = None
            self._sources = None

    def _changed(self, state: dict) -> None:
        log.info("TV: %s", self._describe(state)["state"])

    def on_start(self) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)

    def on_stop(self) -> None:
        self._close()

    def tick(self) -> None:
        self._reachable = self._port_open()
        if not self._reachable:
            self._on_since = None
            self._close()
            return
        try:
            tv = self._connected()
            # Some firmware only tells its state when it changes: after a (re)connection,
            # asked until it answers, or the TV would stay "unknown" until it next changes.
            if tv is not None and not tv.state:
                tv.get_state(timeout=3)
            # Reached while it boots (a cold start), the TV takes the connection but never
            # answers on it: still "unknown" once it is on. A new connection gets its state.
            if tv is not None and not tv.state and time.monotonic() - self._since > STATE_WAIT:
                self._silent += 1
                (log.info if self._silent == 1 else log.debug)(
                    "TV: no state %.0f s after connecting: connecting again", STATE_WAIT)
                self._close()
                return
            if tv is not None and tv.state:
                self._silent = 0
            if tv is not None and self._sources is None and self._describe(tv.state)["state"] == "on":
                self._sources = self._parse_sources(tv.get_sources(timeout=3))
            if tv is not None:
                self._auto_dim(tv)
        except Exception as e:
            self.why = str(e)
            log.debug("TV: %s", e, exc_info=True)

    @staticmethod
    def _parse_sources(raw) -> list[dict]:
        """[{"id", "name"}] from the TV's list of inputs ([] if it did not answer)."""
        if not isinstance(raw, list):
            return []
        return [{"id": str(s["sourceid"]), "name": s.get("displayname") or s.get("sourcename") or str(s["sourceid"])}
                for s in raw if isinstance(s, dict) and s.get("sourceid") is not None]

    # ------------------------------------------------------------ the state

    @staticmethod
    def _describe(raw: dict | None) -> dict:
        if not raw:
            return {"state": "unknown", "source": None}
        if raw.get("statetype") == SLEEP:
            return {"state": "standby", "source": None}
        return {"state": "on", "source": raw.get("sourcename") or raw.get("displayname") or raw.get("sourceid")}

    def state(self) -> dict:
        """{"state": on | standby | off | unknown, "source", "volume", "sources": [{"id", "name"}] | None,
        "picture": the remembered picture mode} (part of CyanHouse's /info)."""
        if not self.running:
            return {"state": "unknown", "source": None, "volume": None, "why": "the TV service is off"}
        if not self._reachable:
            return {"state": "off", "source": None, "volume": None, "why": ""}
        tv = self._tv
        if tv is None or not tv.is_connected:
            return {"state": "unknown", "source": None, "volume": None, "why": self.why}
        out = self._describe(tv.state)
        return {**out, "volume": getattr(tv, "_cached_volume", None) if out["state"] == "on" else None,
                "sources": self._sources or None, "picture": self.picture_mode,
                "why": "" if out["state"] != "unknown" else self.why}

    @property
    def on(self) -> bool:
        return self.state()["state"] == "on"

    # ------------------------------------------------------------ what it does

    def _need(self):
        if not self.running:
            raise RuntimeError("the TV service is off")
        tv = self._connected() if self._port_open() else None
        if tv is None:
            raise RuntimeError("the TV does not answer on the network" + (f" ({self.why})" if self.why else ""))
        return tv

    def _ir(self, command: str) -> None:
        """The IR remote, through CyanHouse's Room actuator."""
        log.info("TV: %s through the IR remote (CyanHouse)", command)
        self.cm.services.get("CyanHouse").send("tv", command)

    def _over_network(self) -> bool:
        return self.running and self.state()["state"] in ("on", "standby")

    def key(self, key: str) -> None:
        with self._lock:
            self._need().send_key(key)

    def source(self, source: str) -> None:
        """Switch to an input: its id, as in state()["sources"]. Sent as is: pyvidaa's set_source
        turns "HDMI1", "TV"... into old numeric ids, which this TV ignores."""
        from pyvidaa.topics import TOPIC_SET_SOURCE, get_topic
        with self._lock:
            tv = self._need()
            if not tv._publish(get_topic(TOPIC_SET_SOURCE, tv.client_id), {"sourceid": source}):
                raise RuntimeError("the TV did not take it")

    # ------------------------------------------------------------ picture mode

    @property
    def picture_mode(self) -> str:
        """The remembered picture mode (Standard if never set)."""
        try:
            mode = (self.dir / "picture_mode").read_text().strip()
        except OSError:
            mode = ""
        return mode if mode in PICTURE_MODES else PICTURE_MODES[0]

    def set_picture(self, mode: str) -> None:
        """Standard or Filmmaker: walks the TV's quick settings, nothing if it is already in it."""
        mode = next((m for m in PICTURE_MODES if m.lower() == str(mode).strip().lower()), None)
        if mode is None:
            raise ValueError(f"picture mode: one of {', '.join(PICTURE_MODES)}")
        if mode == self.picture_mode:
            return
        step = "KEY_DOWN" if mode == PICTURE_MODES[1] else "KEY_UP"
        steps = max(1, int(self.setting("Picture steps")))
        walk = ["KEY_MENU", "KEY_RIGHT", "KEY_RIGHT", "KEY_RIGHT", step, "KEY_OK"] + [step] * (steps - 1) + ["KEY_OK", "KEY_RETURNS", "KEY_RETURNS"]
        log.info("TV: picture mode %s -> %s", self.picture_mode, mode)
        with self._lock:
            tv = self._need()
            if self._describe(tv.state)["state"] != "on":
                raise RuntimeError("the TV is not on")
            for i, key in enumerate(walk):
                if i:
                    time.sleep(KEY_GAP * (2 if walk[i - 1] in ("KEY_MENU", "KEY_OK") else 1))
                tv.send_key(key)
        (self.dir / "picture_mode").write_text(mode)

    def _auto_dim(self, tv) -> None:
        """Filmmaker within the window, Standard outside it: once, the first time the TV is seen on."""
        now = datetime.now().strftime("%H:%M")
        start, end = self.setting("Dim from"), self.setting("Dim until")
        window = start <= now < end if start <= end else (now >= start or now < end)
        mode = PICTURE_MODES[1] if window else PICTURE_MODES[0]
        if mode != self._auto_mode:         # the window opened or closed (or CyanManager started)
            self._auto_mode, self._auto_done = mode, False
        if self._describe(tv.state)["state"] != "on":
            self._on_since = None
            return
        if self._on_since is None:
            self._on_since = time.monotonic()
        if self._auto_done or not self.setting("Auto dim") or time.monotonic() - self._on_since < DIM_WAIT:
            return
        self._auto_done = True              # once, even if the walk fails: no menu walks every 5 s
        if self.picture_mode != mode:
            log.info("TV: auto dim: %s (window %s-%s)", mode, start, end)
            self.set_picture(mode)

    def toggle_picture(self) -> None:
        self.set_picture(PICTURE_MODES[1] if self.picture_mode == PICTURE_MODES[0] else PICTURE_MODES[0])

    def power_off(self) -> None:
        if not self._port_open():
            return                          # already off
        with self._lock:
            tv = self._need()
            if self._describe(tv.state)["state"] != "standby":
                tv.send_key("KEY_POWER")

    def power_on(self) -> None:
        if self._port_open():
            with self._lock:
                tv = self._need()
                if self._describe(tv.state)["state"] != "on":
                    tv.send_key("KEY_POWER")
            return
        threading.Thread(target=self._wake, name="TV wake", daemon=True).start()   # a key never waits

    def _wake(self) -> None:
        from pyvidaa.wol import wake_tv
        try:
            wake_tv(self.setting("MAC"))
        except Exception as e:
            log.warning("TV: wake-on-LAN: %s", e)
        end = time.monotonic() + WAKE_WAIT
        while time.monotonic() < end and not self._stop.is_set():
            if self._port_open():
                self._reachable = True
                return                      # it woke: from deep standby it comes on
            time.sleep(1)
        log.info("TV: no answer to wake-on-LAN: the IR remote, through CyanHouse")
        try:
            self.cm.services.get("CyanHouse").send("tv", "power")
        except Exception as e:
            log.warning("TV: IR power through CyanHouse: %s", e)

    def toggle(self) -> None:
        state = self.state()["state"] if self.running else "unknown"
        if state == "on":
            self.power_off()
        elif state in ("standby", "off"):
            self.power_on()
        else:                               # not seen over the network: the remote's toggle, as before
            self._ir("power")

    def pair(self) -> None:
        """Show the pairing PIN on the TV (then TV_PIN)."""
        with self._lock:
            if not self._need().start_pairing(wait_for_pin=10):
                raise RuntimeError("the TV did not show the PIN")

    def pin(self, pin: str) -> None:
        with self._lock:
            if not self._need().authenticate(str(pin).strip(), timeout=15):
                raise RuntimeError("the TV refused the PIN")
            self.why = ""

    def actions(self) -> list[Action]:
        return [
            Action("TV_POWER", "Turn the Hisense TV on if it is off, off if it is on (without the network: "
                   "the IR remote's power button).", lambda cm, a: self.toggle()),
            Action("TV_ON", "Turn on the Hisense TV.", lambda cm, a: self.power_on()),
            Action("TV_OFF", "Turn off the Hisense TV (standby).", lambda cm, a: self.power_off()),
            Action("TV_SOURCE", "Switch the Hisense TV to an input.", lambda cm, a: self.source(a["source"]),
                   (Param("source", description="its id, from /info's tv.sources (HDMI1, TV, AVS...)"),)),
            Action("TV_KEY", "Press a key of the Hisense TV's remote.", lambda cm, a: self.key(a["key"]),
                   (Param("key", description="KEY_POWER, KEY_OK, KEY_UP, KEY_VOLUMEUP, KEY_HOME..."),)),
            Action("TV_PICTURE", "Switch the Hisense TV's picture mode between Standard (bright) and "
                   "Filmmaker (dim).", lambda cm, a: self.toggle_picture()),
            Action("TV_PICTURE_STANDARD", "Set the Hisense TV's picture mode to Standard (bright).",
                   lambda cm, a: self.set_picture("Standard")),
            Action("TV_PICTURE_FILMMAKER", "Set the Hisense TV's picture mode to Filmmaker (dim).",
                   lambda cm, a: self.set_picture("Filmmaker")),
            Action("TV_PAIR", "Show the pairing PIN on the Hisense TV (then TV_PIN).", lambda cm, a: self.pair()),
            Action("TV_PIN", "Pair with the Hisense TV: the PIN it shows.", lambda cm, a: self.pin(a["pin"]),
                   (Param("pin", description="the 4 digits on the TV"),)),
        ]
