"""The volume on KDE Plasma: PipeWire's default output through pactl, and our symbol
(common/osd) in place of Plasma's, which is turned off meanwhile (plasmaparc's VolumeOsd
and MuteOsd: Plasma shows its own on the volume keys it handles) and given back after.
Plasma's symbol comes from kded's audioshortcutsservice, on every change of the volume
(ours too), and it reads those settings only as it loads: it is loaded again after each
change of them.

pactl's 0..100% is PipeWire's cubic scale, not Windows': the same steps sound a little
different here.
"""
from __future__ import annotations

import logging
import math
import re
import subprocess
import threading
import time

from ..common.osd import OsdProcess
from .borrowed import Borrowed

log = logging.getLogger(__name__)
SINK = "@DEFAULT_SINK@"
NORM = 65536          # pactl's raw volume at 100%
# Plasma's own symbols, off while ours shows: the volume, the mute, and the output switched to
# (that one with ALSA's whole chip list for a name; ours says it short, below the symbol)
PLASMA_OSD = ("VolumeOsd", "MuteOsd", "DefaultOutputDeviceOsd")
CAPTION_S = 2.0      # an output's name not shown this long after the switch: dropped
PLASMA_AUDIO = "audioshortcutsservice"      # kded's module that shows Plasma's symbol


def _pactl(*args: str) -> str:
    return subprocess.run(["pactl", *args], capture_output=True, text=True, timeout=5, check=True).stdout


def _x11_layout() -> str | None:
    """The screens as X11 programs see them (the symbol is one): their places and sizes, and
    the scale (Xft.dpi). Under XWayland, turning on a screen with a larger scale changes
    both, for every screen."""
    try:
        mons = subprocess.run(["xrandr", "--listmonitors"], capture_output=True, text=True, timeout=5)
        dpi = subprocess.run(["xrdb", "-query"], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    if mons.returncode != 0:
        return None
    dpi_line = next((l for l in dpi.stdout.splitlines() if l.startswith("Xft.dpi")), "")
    return mons.stdout.strip() + "\n" + dpi_line.strip()


def short_name(props: dict, description: str) -> str:
    """A name a person would give it: the card as it is sold, and the output's kind
    ("SB Audigy Fx Digital"), not ALSA's chip list ("CA0132 Sound Core3D [Sound Blaster
    Recon3D / ...] (SB1570 SB Audigy Fx) Digital Stereo (IEC958)")."""
    if props.get("device.bus") == "bluetooth":
        return props.get("device.description") or description      # its own name: "Soundcore Life Q30"
    product = props.get("device.product.name") or props.get("device.description") or ""
    if not product:
        return description
    m = re.search(r"\(([^()]*)\)\s*$", product)            # the board's own name, when ALSA adds it
    card = m.group(1) if m else re.sub(r"\s*\[[^\]]*\]", "", product)
    words = card.split()
    if len(words) > 1 and re.fullmatch(r"[A-Z]*\d+[A-Z\d-]*", words[0]):   # a part number first: SB1570
        words = words[1:]
    card = re.sub(r"\s*(HD )?Audio Controller$", "", " ".join(words)).strip() or product
    kind = props.get("device.profile.description", "")
    kind = re.sub(r"\s*\(IEC958\)|\s*Stereo|\s*Surround \d\.\d", "", kind).strip()
    return f"{card} {kind}".strip() if kind and kind.casefold() not in card.casefold() else card


def _plasma(key: str, value: str | None = None) -> str:
    """Read (or write) one of Plasma's audio settings."""
    if value is None:
        return subprocess.run(["kreadconfig6", "--file", "plasmaparc", "--group", "General", "--key", key,
                               "--default", "true"], capture_output=True, text=True, timeout=5).stdout.strip()
    subprocess.run(["kwriteconfig6", "--file", "plasmaparc", "--group", "General", "--key", key,
                    "--type", "bool", value], timeout=5, check=False)
    return value


def _reload_plasma_audio() -> None:
    """kded's audio module loaded again: it reads plasmaparc's settings only as it loads."""
    for method in ("unloadModule", "loadModule"):
        try:
            r = subprocess.run(["gdbus", "call", "--session", "--dest", "org.kde.kded6", "--object-path", "/kded",
                                "--method", f"org.kde.kded6.{method}", PLASMA_AUDIO],
                               capture_output=True, text=True, timeout=15)   # kded is slow at login
        except subprocess.TimeoutExpired:
            # kded still starting, as at login: it reads plasmaparc as it loads, so it gets the settings anyway
            log.warning("Plasma's audio module (%s %s): kded did not answer", method, PLASMA_AUDIO)
            return
        if r.returncode != 0:
            log.warning("Plasma's audio module (%s %s): %s", method, PLASMA_AUDIO, r.stderr.strip())
            return


class KdeVolume:
    def __init__(self, borrowed: Borrowed | None = None):
        # the symbol's window is an X11 one: Wayland lets no window put itself at a place
        self.osd = OsdProcess(env={"QT_QPA_PLATFORM": "xcb"}, layout=_x11_layout)
        self.borrowed = borrowed or Borrowed()
        self._watch: subprocess.Popen | None = None
        self._last: tuple | None = None
        # the output just switched to, and when: said below the next symbol, if that comes soon
        self._caption: tuple[str | None, float] = (None, 0.0)
        # a change made elsewhere (OS level, muted): the Volume service shows it on its own scale
        self.on_change = None
        self.give_back()          # left by a run that crashed

    # ------------------------------------------------------------ the volume

    def level(self) -> float:
        m = re.search(r"(\d+) /", _pactl("get-sink-volume", SINK))
        return int(m.group(1)) / NORM if m else 0.0

    def set_level(self, level: float) -> None:
        # pactl's raw volume: a whole % is too coarse for a level's dB, low down (2% to 1%: 18 dB)
        _pactl("set-sink-volume", SINK, str(round(level * NORM)))

    def decibels_at(self, level: float) -> float:
        # PipeWire's own volume is cubic: what it takes off is 60 log10(level) dB, as measured
        # on its output (tests/test_more_services.py)
        return 60 * math.log10(level) if level > 0 else float("-inf")

    def muted(self) -> bool:
        return "yes" in _pactl("get-sink-mute", SINK)

    def set_muted(self, muted: bool) -> None:
        _pactl("set-sink-mute", SINK, "1" if muted else "0")

    def device(self) -> str:
        return next((o["name"] for o in self.outputs() if o["default"]), _pactl("get-default-sink").strip())

    def outputs(self) -> list[dict]:
        default = _pactl("get-default-sink").strip()
        out = []
        for block in _pactl("list", "sinks").split("\n\n"):
            name = re.search(r"^\s*Name: (.*)$", block, re.M)
            if not name:
                continue
            props = dict(re.findall(r'^\s*([\w.]+) = "(.*)"$', block, re.M))
            desc = re.search(r"^\s*Description: (.*)$", block, re.M)
            sid = name.group(1).strip()
            out.append({"id": sid, "name": short_name(props, desc.group(1).strip() if desc else sid),
                        "default": sid == default})
        return out

    def set_output(self, output_id: str) -> None:
        _pactl("set-default-sink", output_id)
        self._caption = (self._name_of(output_id), time.monotonic())

    def _name_of(self, output_id: str) -> str | None:
        return next((o["name"] for o in self.outputs() if o["id"] == output_id), None)

    # ------------------------------------------------------------ the symbol

    def start_display(self) -> None:
        for key in PLASMA_OSD:
            self.borrowed.keep(f"plasmaparc/{key}", _plasma(key))
            _plasma(key, "false")
        _reload_plasma_audio()
        self.osd.start()
        self._last = self._read()
        self._watch = subprocess.Popen(["pactl", "subscribe"], stdout=subprocess.PIPE, text=True)
        threading.Thread(target=self._follow, args=(self._watch,), name="volume-watch", daemon=True).start()

    def stop_display(self) -> None:
        w, self._watch = self._watch, None
        if w is not None:
            w.terminate()
        self.osd.stop()
        self.give_back()

    def give_back(self) -> None:
        keys = self.borrowed.keys("plasmaparc/")
        for k in keys:
            _plasma(k.split("/", 1)[1], self.borrowed.get(k))
            self.borrowed.give_back(k)
        if keys:
            _reload_plasma_audio()

    def show(self, level: float, muted: bool, text: str | None = None) -> None:
        (caption, at), self._caption = self._caption, (None, 0.0)
        if time.monotonic() - at > CAPTION_S:
            caption = None
        self.osd.show(level, muted, text, caption)

    def _read(self) -> tuple | None:
        try:
            return _pactl("get-default-sink").strip(), self.level(), self.muted()
        except Exception:
            return None

    def _follow(self, proc: subprocess.Popen) -> None:
        """Every change of the default output's volume, whoever makes it (the keys, the
        panel, an application), shows the symbol."""
        for line in proc.stdout:
            if proc is not self._watch:
                break
            if "on sink #" not in line and "on server" not in line:
                continue
            now = self._read()
            if now is None or now == self._last:
                continue
            if self._last is not None and now[0] != self._last[0]:      # another output: say which
                self._caption = (self._name_of(now[0]), time.monotonic())
            self._last = now
            (self.on_change or self.show)(now[1], now[2])
