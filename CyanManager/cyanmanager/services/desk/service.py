"""Desk: what a key does at the desk -- the media keys, typing, sounds -- and the
voices (<config dir>/voices/<voice>/*.m4a|wav|mp4: a random clip of one, played on the phone's
request). The keys and the sounds are the platform's (Input and Sound backends).

Nothing keeps running: the actions work whenever there are backends.
"""
from __future__ import annotations

import io
import logging
import math
import random
import struct
import threading
import wave
from pathlib import Path
from typing import TYPE_CHECKING

from cyanmanager.core.actions import Action, Param
from ..base import BaseService

# Which player gets a media action: an id of the platform's media.players(); none, the media key.
_PLAYER = Param("player", description="a media player's id (CyanHouse lists them); none: the media key", required=False)

if TYPE_CHECKING:
    from ..ports import InputBackend, SoundBackend

NAME = "Desk"
FULL_AT = "Alarm full up to (dB)"
log = logging.getLogger(__name__)
SOUNDS = Path(__file__).parent / "sounds"
VOICE_EXTENSIONS = (".wav", ".mp4", ".m4a", ".mp3", ".ogg")


# The old CyanManager's get_relative_volume: the alarm plays at its full up to one system volume,
# and above it as much lower as the volume is higher -- it sounds the same at any volume above.
# That volume is a setting, in dB (what the volume takes off a sound): the same loudness on every
# OS, whatever its curve, and whatever the Volume service's levels (or with it off). A sound is
# played relative to the alarm (0.15 then).
ALARM = 0.15
OLD_FULL_DB = 20 * math.log10(ALARM * 0.3)     # where the old one reached full: -26.9 dB taken off
DEFAULT_FULL_DB = round(OLD_FULL_DB, 1)
FULL_DB_MIN = -100.0


def relative_volume(absolute: float, now_db: float, full_db: float) -> float:
    """What a sound (`absolute`: 0.15 the alarm) is played at, the system volume taking `now_db`
    off, when the alarm is at its full where it takes `full_db` off."""
    if now_db == float("-inf") or now_db <= full_db:
        return min(1.0, absolute / ALARM)
    return min(1.0, absolute / ALARM * 10 ** ((full_db - now_db) / 20))


def alarm_wav(seconds: float = 1.5, volume: float = 0.15, rate: int = 44100) -> bytes:
    """The old alarm: two square waves (1 kHz, 100 Hz), pulsed five times a second."""
    frames = bytearray()
    for i in range(int(rate * seconds)):
        t = i / rate
        tone = (math.copysign(1, math.sin(2 * math.pi * 1000 * t)) + math.copysign(1, math.sin(2 * math.pi * 100 * t))) / 2
        pulse = 0.35 if math.sin(2 * math.pi * 5 * t) > 0 else 0.0
        frames += struct.pack("<h", int(32767 * max(-1.0, min(1.0, tone * pulse * volume))))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(bytes(frames))
    return buf.getvalue()


class DeskService(BaseService):
    name = NAME
    description = "Media keys, sounds, voices."
    default_enabled = True

    def __init__(self, cm, input: "InputBackend | None", sound: "SoundBackend | None", volume=None):
        super().__init__(cm)
        self.input = input
        self.sound = sound
        self.volume = volume          # the Volume backend: its curve keeps the alarm as loud at any volume
        if volume is not None:
            self.settings = (Param(FULL_AT, "number", f"the system volume, in dB below its full ({FULL_DB_MIN:g} to 0), "
                                   "up to which the alarm plays at its full; above it, the alarm is played lower, as "
                                   f"loud at any volume ({DEFAULT_FULL_DB:g}: the old one's)", default=DEFAULT_FULL_DB),)
        self._last_clip: dict[str, str] = {}
        self._lock = threading.Lock()

    @property
    def available(self) -> str | None:
        return None if (self.input or self.sound) else "no keyboard or sound on this platform yet"

    # ------------------------------------------------------------ sounds

    def _sound(self) -> "SoundBackend":
        if self.sound is None:
            raise RuntimeError("no sound on this platform yet")
        return self.sound

    def _relative(self, absolute: float) -> float:
        if self.volume is None:
            raise RuntimeError("no system volume to play this sound by on this platform")
        try:
            full_db = min(0.0, max(FULL_DB_MIN, float(self.setting(FULL_AT))))
        except (TypeError, ValueError):
            full_db = DEFAULT_FULL_DB
        if math.isnan(full_db):
            full_db = DEFAULT_FULL_DB
        return relative_volume(absolute, self.volume.decibels_at(self.volume.level()), full_db)

    def ring_alarm(self) -> None:
        """The old RING_ALARM: 0.15, relative to the system volume."""
        self._sound().play_wav(alarm_wav(volume=self._relative(0.15)))

    def special(self) -> None:
        """The old SPECIAL: the shocking sound at 0.1, relative to the system volume."""
        self._sound().play(SOUNDS / "shocking.mp3", self._relative(0.1))

    def voices_dir(self) -> Path:
        return Path(self.cm.platform.config_dir) / "voices"

    def voices(self) -> list[str]:
        d = self.voices_dir()
        return sorted(p.name for p in d.iterdir() if p.is_dir()) if d.is_dir() else []

    def play_voice(self, voice: str) -> str:
        """A random clip of the voice, not the one it played last; returns its file name.
        KeyError if there is no such voice, FileNotFoundError if it has no clip."""
        if voice not in self.voices():
            raise KeyError(voice)
        folder = self.voices_dir() / voice
        clips = sorted(p.name for p in folder.iterdir() if p.suffix.lower() in VOICE_EXTENSIONS)
        if not clips:
            raise FileNotFoundError(f"no clip in voice {voice!r}")
        with self._lock:
            chosen = random.choice([c for c in clips if c != self._last_clip.get(voice)] or clips)
            self._last_clip[voice] = chosen
        self._sound().play(folder / chosen)
        return chosen

    # ------------------------------------------------------------ actions

    def _media(self, args: dict, command: str, key: str) -> None:
        """To the player named (an id of media.players(), CyanHouse's PC tab), or else as the media key."""
        if args.get("player"):
            from cyanmanager.platform import media
            media().command(args["player"], command)
        else:
            self.input.press(key)

    def actions(self) -> list[Action]:
        out = []
        if self.input is not None:
            out += [
                Action("PLAY_PAUSE", "Play or pause the media that is playing.", lambda cm, a: self._media(a, "PlayPause", "play/pause"),
                       (_PLAYER,)),
                Action("NEXT", "Go to the next track of whatever media is playing.", lambda cm, a: self._media(a, "Next", "next track"),
                       (_PLAYER,)),
                Action("PREV", "Go to the previous track of whatever media is playing.", lambda cm, a: self._media(a, "Previous", "previous track"),
                       (_PLAYER,)),
                Action("PRESS_KEY", "Press a key or a chord.", lambda cm, a: self.input.press(a["key"]),
                       (Param("key", description='e.g. "enter", "ctrl+c", "play/pause"'),)),
                Action("TYPE_TEXT", "Type text where the cursor is.", lambda cm, a: self.input.type_text(a["text"]),
                       (Param("text"),)),
                Action("TYPE_PASSWORD", "Type the password DLR-toolkit set, where the cursor is (kept in memory only).",
                       lambda cm, a: cm.password.type_with(self.input.type_text), hotkey_only=True),
            ]
        if self.sound is not None:
            out += [
                Action("SPECIAL", "Play the shocking sound.", lambda cm, a: self.special()),
                Action("RING_ALARM", "Ring the alarm sound.", lambda cm, a: self.ring_alarm()),
                Action("PLAY_VOICE", "Play a clip of one of the voices.", lambda cm, a: self.play_voice(a["voice"]),
                       (Param("voice", description="the voice's folder name"),)),
            ]
        return out
