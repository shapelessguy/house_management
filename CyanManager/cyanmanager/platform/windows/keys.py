"""Key chords as Windows names them: virtual-key codes and RegisterHotKey's modifier bits.

Pure data, importable on any OS: the old CyanManager's profiles stored hotkeys as these
codes, and are read wherever they are opened (legacy.py).
"""
from __future__ import annotations

from cyanmanager.services.hotkeys.keys import Chord, ChordError

# The virtual-key code of each key (NumEnter has none of its own: it is Enter).
VK: dict[str, int] = {
    **{chr(c): c for c in range(ord("A"), ord("Z") + 1)},
    **{str(n): 0x30 + n for n in range(10)},
    **{f"F{n}": 0x6F + n for n in range(1, 25)},
    **{f"Num{n}": 0x60 + n for n in range(10)},
    "NumMultiply": 0x6A, "NumAdd": 0x6B, "NumSubtract": 0x6D, "NumDecimal": 0x6E, "NumDivide": 0x6F,
    "Space": 0x20, "Enter": 0x0D, "Tab": 0x09, "Escape": 0x1B, "Backspace": 0x08, "Insert": 0x2D,
    "Delete": 0x2E, "Home": 0x24, "End": 0x23, "PageUp": 0x21, "PageDown": 0x22,
    "Left": 0x25, "Up": 0x26, "Right": 0x27, "Down": 0x28, "Print": 0x2C, "Pause": 0x13, "ScrollLock": 0x91,
    "VolumeMute": 0xAD, "VolumeDown": 0xAE, "VolumeUp": 0xAF,
    "MediaNext": 0xB0, "MediaPrevious": 0xB1, "MediaStop": 0xB2, "MediaPlay": 0xB3,
    "Semicolon": 0xBA, "Equal": 0xBB, "Comma": 0xBC, "Minus": 0xBD, "Period": 0xBE, "Slash": 0xBF,
    "Backquote": 0xC0, "BracketLeft": 0xDB, "Backslash": 0xDC, "BracketRight": 0xDD, "Quote": 0xDE,
}
_VK_NAME = {vk: name for name, vk in VK.items()}
# RegisterHotKey's modifier bits
MOD = {"Alt": 1, "Ctrl": 2, "Shift": 4, "Meta": 8}


def from_vk(vk: int, mods: int) -> Chord:
    name = _VK_NAME.get(int(vk))
    if name is None:
        raise ChordError(f"no key for Windows virtual-key code {vk}")
    return Chord(name, frozenset(m for m, bit in MOD.items() if int(mods) & bit))


def to_vk(chord: Chord) -> tuple[int, int]:
    """(virtual-key code, modifier bits); KeyError if Windows has no key for it."""
    return VK[chord.key], sum(MOD[m] for m in chord.modifiers)
