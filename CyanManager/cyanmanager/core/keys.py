"""Key chords, by name, the same on every OS: "Ctrl+Alt+Num6", "Meta+F1", "VolumeUp".

A profile stores chords as these strings; each platform turns a name into its own
key code.
"""
from __future__ import annotations

from dataclasses import dataclass

MODIFIERS = ("Ctrl", "Alt", "Shift", "Meta")
_MOD_ALIASES = {"ctrl": "Ctrl", "control": "Ctrl", "alt": "Alt", "shift": "Shift",
                "meta": "Meta", "win": "Meta", "super": "Meta", "cmd": "Meta"}

KEYS: tuple[str, ...] = (
    *(chr(c) for c in range(ord("A"), ord("Z") + 1)),
    *(str(n) for n in range(10)),
    *(f"F{n}" for n in range(1, 25)),
    *(f"Num{n}" for n in range(10)),
    "NumAdd", "NumSubtract", "NumMultiply", "NumDivide", "NumDecimal", "NumEnter",
    "Space", "Enter", "Tab", "Escape", "Backspace", "Insert", "Delete", "Home", "End", "PageUp", "PageDown",
    "Left", "Right", "Up", "Down", "Print", "Pause", "ScrollLock",
    "VolumeUp", "VolumeDown", "VolumeMute", "MediaPlay", "MediaStop", "MediaNext", "MediaPrevious",
    "Minus", "Equal", "Comma", "Period", "Slash", "Semicolon", "Quote", "BracketLeft", "BracketRight",
    "Backslash", "Backquote",
)
_KEY_LOOKUP = {k.casefold(): k for k in KEYS}


class ChordError(ValueError):
    pass


@dataclass(frozen=True)
class Chord:
    key: str
    modifiers: frozenset[str] = frozenset()

    @classmethod
    def parse(cls, text: str) -> "Chord":
        parts = text.replace(" ", "").split("+")
        if not all(parts):                        # "", "Ctrl+", "Ctrl++"
            raise ChordError(f"not a key chord: {text!r}")
        *mods, key = parts
        canon = set()
        for m in mods:
            name = _MOD_ALIASES.get(m.casefold())
            if name is None:
                raise ChordError(f"unknown modifier {m!r} in {text!r}")
            canon.add(name)
        k = _KEY_LOOKUP.get(key.casefold())
        if k is None:
            raise ChordError(f"unknown key {key!r} in {text!r}")
        return cls(k, frozenset(canon))

    def __str__(self) -> str:
        return "+".join([*(m for m in MODIFIERS if m in self.modifiers), self.key])

    @property
    def slug(self) -> str:
        """A name for it made of [a-z0-9_]: an id the OS can store."""
        return str(self).lower().replace("+", "_")
