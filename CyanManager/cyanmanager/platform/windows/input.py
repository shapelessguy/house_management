"""Keys and the mouse on Windows: SendInput. Text goes as Unicode characters, whatever the
keyboard layout; a chord's keys as virtual keys. Screenshots are ShareX's, by its keys, as
the old CyanManager took them (Ctrl+Alt+Shift+S a region, +D the active window).

Windows refuses input into a program running as administrator from one that is not (UIPI):
CyanManager sends it all through the admin helper (admin.py), which runs this same code elevated.
"""
from __future__ import annotations

import ctypes
import threading
import time
from ctypes import wintypes as W

from ..common.keynames import KEYS, split_chord
from . import win32

INPUT_MOUSE, INPUT_KEYBOARD = 0, 1
MOUSEEVENTF_MOVE, MOUSEEVENTF_WHEEL = 0x0001, 0x0800
BUTTONS = {"left": (0x0002, 0x0004), "right": (0x0008, 0x0010), "middle": (0x0020, 0x0040)}
KEYEVENTF_EXTENDEDKEY, KEYEVENTF_KEYUP, KEYEVENTF_UNICODE = 0x1, 0x2, 0x4
WHEEL_DELTA = 120
VK_RETURN = 0x0D
# keys that are "extended" (the grey ones): without the flag some programs read the numpad's
EXTENDED = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E, 0x5B, 0x5C, 0x5D, 0xA3, 0xA5,
            0x2C, 0x6F, 0x90}


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", W.LONG), ("dy", W.LONG), ("mouseData", W.DWORD), ("dwFlags", W.DWORD),
                ("time", W.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", W.WORD), ("wScan", W.WORD), ("dwFlags", W.DWORD), ("time", W.DWORD),
                ("dwExtraInfo", ctypes.c_size_t)]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", W.DWORD), ("wParamL", W.WORD), ("wParamH", W.WORD)]


class _U(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", W.DWORD), ("u", _U)]


SendInput = win32._proto(win32.user32, "SendInput", W.UINT, W.UINT, ctypes.POINTER(INPUT), ctypes.c_int)
VkKeyScanW = win32._proto(win32.user32, "VkKeyScanW", ctypes.c_short, W.WCHAR)
GetAsyncKeyState = win32._proto(win32.user32, "GetAsyncKeyState", ctypes.c_short, ctypes.c_int)
MODIFIERS = (0xA0, 0xA1, 0xA2, 0xA3, 0xA4, 0xA5, 0x5B, 0x5C)      # left and right Shift, Ctrl, Alt, Win
MODIFIER_WAIT = 2.0


def _send(items: list[INPUT]) -> None:
    arr = (INPUT * len(items))(*items)
    if SendInput(len(items), arr, ctypes.sizeof(INPUT)) != len(items):
        raise OSError(ctypes.get_last_error(), "SendInput was refused (a program run as administrator?)")


def _mouse(flags: int, dx: int = 0, dy: int = 0, data: int = 0) -> INPUT:
    return INPUT(INPUT_MOUSE, _U(mi=MOUSEINPUT(dx, dy, data & 0xFFFFFFFF, flags, 0, 0)))


def _key(vk: int, up: bool) -> INPUT:
    flags = (KEYEVENTF_KEYUP if up else 0) | (KEYEVENTF_EXTENDEDKEY if vk in EXTENDED else 0)
    return INPUT(INPUT_KEYBOARD, _U(ki=KEYBDINPUT(vk, 0, flags, 0, 0)))


def _unicode(unit: int, up: bool) -> INPUT:
    return INPUT(INPUT_KEYBOARD, _U(ki=KEYBDINPUT(0, unit, KEYEVENTF_UNICODE | (KEYEVENTF_KEYUP if up else 0), 0, 0)))


def _vk(name: str) -> int:
    if name in KEYS:
        return KEYS[name][1]
    if len(name) == 1:
        r = VkKeyScanW(name)
        if r != -1:
            return r & 0xFF
    raise ValueError(f"no key {name!r}")


def _modifiers_up() -> None:
    """Wait for the hotkey that asked for text to be let go: with its Ctrl or Alt still down, a
    program takes the characters for shortcuts. Held for longer, they are released for it."""
    held = lambda: [vk for vk in MODIFIERS if GetAsyncKeyState(vk) & 0x8000]     # noqa: E731
    until = time.monotonic() + MODIFIER_WAIT
    while (down := held()) and time.monotonic() < until:
        time.sleep(0.02)
    if down:
        _send([_key(vk, True) for vk in down])


class WindowsInput:
    def __init__(self):
        self._lock = threading.Lock()

    def move(self, dx: int, dy: int) -> None:
        _send([_mouse(MOUSEEVENTF_MOVE, int(dx), int(dy))])

    def click(self, button: str = "left") -> None:
        down, up = BUTTONS.get(button, BUTTONS["left"])
        _send([_mouse(down), _mouse(up)])

    def scroll(self, steps: float) -> None:
        data = round(steps * WHEEL_DELTA)      # parts of a notch too, as the old CyanManager
        if data:
            _send([_mouse(MOUSEEVENTF_WHEEL, data=data)])

    def press(self, key: str) -> None:
        vks = [_vk(p) for p in split_chord(key)]
        with self._lock:
            _send([_key(v, False) for v in vks] + [_key(v, True) for v in reversed(vks)])

    def type_text(self, text: str) -> None:
        items: list[INPUT] = []
        for ch in text:
            if ch == "\n":
                items += [_key(VK_RETURN, False), _key(VK_RETURN, True)]
                continue
            data = ch.encode("utf-16-le")
            for i in range(0, len(data), 2):
                unit = int.from_bytes(data[i:i + 2], "little")
                items += [_unicode(unit, False), _unicode(unit, True)]
        if items:
            with self._lock:
                _modifiers_up()
                _send(items)

    def screenshot(self) -> None:
        self.press("alt+ctrl+shift+s")
