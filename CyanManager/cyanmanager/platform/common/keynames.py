"""Key names as the phone and the old CyanManager send them ("enter", "ctrl+c", "play/pause",
"next track"...), and each one's code on Linux (evdev) and Windows (virtual key)."""
from __future__ import annotations

# name -> (evdev code, Windows virtual key)
KEYS: dict[str, tuple[int, int]] = {
    "esc": (1, 0x1B), "escape": (1, 0x1B), "backspace": (14, 0x08), "tab": (15, 0x09),
    "enter": (28, 0x0D), "return": (28, 0x0D), "space": (57, 0x20), "caps lock": (58, 0x14),
    "ctrl": (29, 0x11), "control": (29, 0x11), "left ctrl": (29, 0xA2), "right ctrl": (97, 0xA3),
    "shift": (42, 0x10), "left shift": (42, 0xA0), "right shift": (54, 0xA1),
    "alt": (56, 0x12), "left alt": (56, 0xA4), "right alt": (100, 0xA5), "alt gr": (100, 0xA5),
    "windows": (125, 0x5B), "win": (125, 0x5B), "meta": (125, 0x5B), "super": (125, 0x5B), "cmd": (125, 0x5B),
    "left": (105, 0x25), "up": (103, 0x26), "right": (106, 0x27), "down": (108, 0x28),
    "home": (102, 0x24), "end": (107, 0x23), "page up": (104, 0x21), "page down": (109, 0x22),
    "insert": (110, 0x2D), "delete": (111, 0x2E), "del": (111, 0x2E),
    "print screen": (99, 0x2C), "menu": (127, 0x5D),
    "play/pause": (164, 0xB3), "play/pause media": (164, 0xB3), "next track": (163, 0xB0),
    "previous track": (165, 0xB1), "stop media": (166, 0xB2),
    "volume up": (115, 0xAF), "volume down": (114, 0xAE), "volume mute": (113, 0xAD),
}
for i in range(1, 13):
    KEYS[f"f{i}"] = (58 + i if i <= 10 else 76 + i, 0x6F + i)

# US positions of letters and digits on Linux (the layout is read when typing text;
# a chord's letter is taken by its position, as a shortcut is)
_ROWS = {"qwertyuiop": 16, "asdfghjkl": 30, "zxcvbnm": 44}
LETTERS: dict[str, int] = {c: start + i for row, start in _ROWS.items() for i, c in enumerate(row)}
DIGITS: dict[str, int] = {str((i + 1) % 10): 2 + i for i in range(10)}
MODIFIERS = {"ctrl", "control", "left ctrl", "right ctrl", "shift", "left shift", "right shift", "alt",
             "left alt", "right alt", "alt gr", "windows", "win", "meta", "super", "cmd"}


def split_chord(text: str) -> list[str]:
    """"ctrl+shift+t" -> ["ctrl", "shift", "t"]; "+" alone is the plus key."""
    t = text.strip().lower()
    if t in ("+", "plus"):
        return ["+"]
    parts = [p.strip() for p in t.split("+")]
    return [p if p else "+" for p in parts]
