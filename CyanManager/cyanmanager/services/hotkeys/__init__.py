"""Hotkeys: key chords that run actions, also when the page is closed."""
from .keys import KEYS, Chord, ChordError
from .service import NAME, SECTION, Binding, HotkeyService

__all__ = ["KEYS", "Chord", "ChordError", "NAME", "SECTION", "Binding", "HotkeyService"]
