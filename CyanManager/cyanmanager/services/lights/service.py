"""Lights (was PC devices): the mousepad's and the motherboard's lights, through OpenRGB's SDK server
(openrgb-python), which this starts if it is not running. OpenRGB itself is the platform's
to find (Programs backend): its program differs by OS, its protocol does not.
"""
from __future__ import annotations

import logging
import socket
import threading
import time
from typing import TYPE_CHECKING

from cyanmanager.core.actions import Action, Param
from ..base import BaseService

if TYPE_CHECKING:
    from ..ports import ProgramsBackend

NAME = "Lights"
log = logging.getLogger(__name__)
PORT = 6743
OPENRGB_UNIT = "cyanmanager-openrgb"     # its own systemd unit, stopped after CyanManager's (the lights off at our end)
DETECTING = 30.0     # s after the start: OpenRGB opens its server first and finds the devices after
ON = (0, 180, 255)
OFF = (0, 0, 0)
DEVICES = {"mousepad": "MOUSEMAT", "motherboard": "MOTHERBOARD", "keyboard": "KEYBOARD", "mouse": "MOUSE",
           "ram": "DRAM", "gpu": "GPU", "strip": "LEDSTRIP", "cooler": "COOLER"}


def parse_color(text: str) -> tuple[int, int, int]:
    """"#00b4ff", "00b4ff" or "0,180,255"."""
    t = text.strip().lstrip("#")
    if "," in t:
        r, g, b = (int(x) for x in t.split(","))
    elif len(t) == 6:
        r, g, b = int(t[0:2], 16), int(t[2:4], 16), int(t[4:6], 16)
    else:
        raise ValueError(f"not a colour: {text!r}")
    if not all(0 <= x <= 255 for x in (r, g, b)):
        raise ValueError(f"not a colour: {text!r}")
    return r, g, b


class LightsService(BaseService):
    name = NAME
    description = "Mousepad and motherboard lights."
    default_enabled = True
    loads_in_background = True       # STARTING until OpenRGB's server answers

    def __init__(self, cm, programs: "ProgramsBackend | None"):
        super().__init__(cm)
        self.programs = programs
        self._lock = threading.Lock()
        self._started = 0.0
        self._colors: dict[str, tuple[int, int, int]] = {}    # device -> the colour it has, as last set or read

    @property
    def available(self) -> str | None:
        try:
            import openrgb  # noqa: F401
        except ImportError:
            return "openrgb-python is not installed"
        if not self._listening() and (self.programs is None or not self.programs.find("openrgb")):
            return "OpenRGB is not installed"
        return None

    @staticmethod
    def _listening() -> bool:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(0.5)
            return s.connect_ex(("127.0.0.1", PORT)) == 0

    def on_start(self) -> None:
        self._started = time.monotonic()
        if not self._listening():
            exe = self.programs.find("openrgb")
            argv = [exe, "--server", "--startminimized", "--server-port", str(PORT)]
            outliving = getattr(self.programs, "spawn_outliving", None)
            outliving(argv, OPENRGB_UNIT) if outliving else self.programs.spawn(argv)
        self.in_background(self._wait_up, "starting OpenRGB")

    def _wait_up(self) -> None:
        for _ in range(30):
            if self._listening() or self.sleep(1):
                threading.Thread(target=self._read_mousepad, name="lights-read", daemon=True).start()
                return
        raise RuntimeError(f"OpenRGB did not open its server on port {PORT}")

    def _read_mousepad(self) -> None:
        """The mousepad's colour as OpenRGB has it, once after the start (state() is right after a
        restart too), unless a set_color came first. Asked each second until DETECTING has passed."""
        from openrgb.utils import DeviceType
        while "mousepad" not in self._colors:
            try:
                got = self._get(DeviceType.MOUSEMAT)
                if got is not None:
                    self._colors.setdefault("mousepad", got)
                    return
            except Exception as e:
                log.debug("reading the mousepad: %s", e)
            if time.monotonic() - self._started > DETECTING or self.sleep(1):
                return

    @staticmethod
    def _get(kind) -> tuple[int, int, int] | None:
        """The first device of that type's colour: the brightest of its LEDs (all black: off).
        None if OpenRGB has no such device (yet)."""
        from openrgb import OpenRGBClient
        client = OpenRGBClient(address="127.0.0.1", port=PORT, name="CyanManager")
        try:
            found = [d for d in client.devices if d.type == kind]
            if not found:
                return None
            colors = [(c.red, c.green, c.blue) for c in found[0].colors] or [OFF]
            return max(colors, key=sum)
        finally:
            client.disconnect()

    def state(self, device: str = "mousepad") -> str | None:
        """"on", "off" (black), or None while it is not known yet."""
        color = self._colors.get(device)
        return None if color is None else "off" if color == OFF else "on"

    def set_color(self, device: str, color: tuple[int, int, int]) -> None:
        """One device's colour, the first of its type (mousepad, motherboard...). Just after the
        start (the session's start lights them) OpenRGB may not answer yet or not have found the
        device yet: then it is asked again each second, until DETECTING has passed."""
        from openrgb.utils import DeviceType, RGBColor
        kind = DeviceType[DEVICES.get(device.casefold(), device.upper())]
        with self._lock:
            while True:
                try:
                    if self._set(kind, RGBColor(*color)):
                        self._colors[device.casefold()] = tuple(color)
                        return
                    why: Exception = ValueError(f"OpenRGB sees no {device}")
                except (OSError, TimeoutError) as e:
                    why = e
                if time.monotonic() - self._started > DETECTING or self.sleep(1):
                    raise why

    @staticmethod
    def _set(kind, color) -> bool:
        """False if OpenRGB has no such device (yet)."""
        from openrgb import OpenRGBClient
        client = OpenRGBClient(address="127.0.0.1", port=PORT, name="CyanManager")
        try:
            found = [d for d in client.devices if d.type == kind]
            if found:
                found[0].set_color(color)
            return bool(found)
        finally:
            client.disconnect()

    def lights(self, on: bool) -> None:
        """Mousepad and motherboard, both (the session's start and end)."""
        for d in ("motherboard", "mousepad"):
            try:
                self.set_color(d, ON if on else OFF)
            except Exception as e:
                log.info("%s light: %s", d, e)
            time.sleep(0.1)

    def actions(self) -> list[Action]:
        out = []
        for dev in ("mousepad", "motherboard"):
            up = dev.upper()
            out.append(Action(f"TURN_ON_{up}", f"Light the {dev} up in cyan.",
                              lambda cm, a, d=dev: self.set_color(d, ON)))
            out.append(Action(f"TURN_OFF_{up}", f"Turn the {dev}'s light off.",
                              lambda cm, a, d=dev: self.set_color(d, OFF)))
        out.append(Action("RGB_COLOR", "Set a PC device's light to a colour.",
                          lambda cm, a: self.set_color(a["device"], parse_color(a["color"])),
                          (Param("device", description="mousepad, motherboard, keyboard, mouse, ram, gpu..."),
                           Param("color", description="#rrggbb or r,g,b"))))
        return out
