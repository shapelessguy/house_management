"""Keys and the mouse on KDE Plasma (Wayland): a virtual keyboard and a virtual mouse of our
own, through the kernel's uinput (/dev/uinput: the logged-in user has it on Fedora). KWin
takes them as any other device, so the keyboard layout in use applies to them too: text is
typed by finding, in that layout (libxkbcommon), the key and the level that make each
character; one the layout cannot make is left out.

Screenshots are Spectacle's.
"""
from __future__ import annotations

import configparser
import ctypes
import ctypes.util
import fcntl
import logging
import os
import struct
import subprocess
import threading
import time
from pathlib import Path

from ..common.keynames import DIGITS, KEYS, LETTERS, split_chord

log = logging.getLogger(__name__)

EV_SYN, EV_KEY, EV_REL = 0, 1, 2
SYN_REPORT = 0
REL_X, REL_Y, REL_HWHEEL, REL_WHEEL, REL_WHEEL_HI_RES = 0, 1, 6, 8, 11
WHEEL_DELTA = 120          # a notch, in REL_WHEEL_HI_RES units (as on Windows)
BTN_LEFT, BTN_RIGHT, BTN_MIDDLE = 272, 273, 274
KEY_LEFTSHIFT, KEY_RIGHTALT = 42, 100
UI_SET_EVBIT, UI_SET_KEYBIT, UI_SET_RELBIT = 0x40045564, 0x40045565, 0x40045566
UI_DEV_SETUP, UI_DEV_CREATE, UI_DEV_DESTROY = 0x405C5503, 0x5501, 0x5502
BUS_VIRTUAL = 0x06


class _Device:
    """One uinput device."""

    def __init__(self, name: str, keys: list[int], rels: list[int]):
        self.fd = os.open("/dev/uinput", os.O_WRONLY | os.O_NONBLOCK)
        fcntl.ioctl(self.fd, UI_SET_EVBIT, EV_SYN)
        if keys:
            fcntl.ioctl(self.fd, UI_SET_EVBIT, EV_KEY)
            for k in keys:
                fcntl.ioctl(self.fd, UI_SET_KEYBIT, k)
        if rels:
            fcntl.ioctl(self.fd, UI_SET_EVBIT, EV_REL)
            for r in rels:
                fcntl.ioctl(self.fd, UI_SET_RELBIT, r)
        setup = struct.pack("HHHH80sI", BUS_VIRTUAL, 0x1209, 0xC7A0, 1, name.encode()[:79], 0)
        fcntl.ioctl(self.fd, UI_DEV_SETUP, setup)
        fcntl.ioctl(self.fd, UI_DEV_CREATE)
        time.sleep(0.3)               # the compositor has to see the new device first

    def emit(self, events: list[tuple[int, int, int]]) -> None:
        data = b"".join(struct.pack("llHHi", 0, 0, t, c, v) for t, c, v in events)
        os.write(self.fd, data + struct.pack("llHHi", 0, 0, EV_SYN, SYN_REPORT, 0))

    def close(self) -> None:
        try:
            fcntl.ioctl(self.fd, UI_DEV_DESTROY)
        finally:
            os.close(self.fd)


# ---------------------------------------------------------------- the layout (libxkbcommon)

class _RuleNames(ctypes.Structure):
    _fields_ = [(n, ctypes.c_char_p) for n in ("rules", "model", "layout", "variant", "options")]


def _layout() -> dict[str, str]:
    """The keyboard layout Plasma uses: its own setting (kxkbrc), else the system's."""
    out = {"model": "pc105", "layout": "us", "variant": "", "options": ""}
    kx = configparser.ConfigParser(interpolation=None)
    kx.read(Path.home() / ".config" / "kxkbrc")
    if kx.has_section("Layout") and kx["Layout"].get("LayoutList"):
        sec = kx["Layout"]
        out.update(layout=sec.get("LayoutList", "us").split(",")[0],
                   variant=sec.get("VariantList", "").split(",")[0],
                   model=sec.get("Model", "pc105"), options=sec.get("Options", ""))
        return out
    try:
        text = subprocess.run(["localectl", "status"], capture_output=True, text=True, timeout=3).stdout
    except (OSError, subprocess.TimeoutExpired):
        return out
    for line in text.splitlines():
        k, _, v = line.partition(":")
        k, v = k.strip(), v.strip()
        if k == "X11 Layout":
            out["layout"] = v.split(",")[0]
        elif k == "X11 Variant":
            out["variant"] = v.split(",")[0]
        elif k == "X11 Model":
            out["model"] = v
        elif k == "X11 Options":
            out["options"] = v
    return out


def char_map() -> dict[str, tuple[int, bool, bool]]:
    """Character -> (evdev code, shift, AltGr) in the layout in use."""
    lib = ctypes.CDLL(ctypes.util.find_library("xkbcommon") or "libxkbcommon.so.0")
    lib.xkb_context_new.restype = ctypes.c_void_p
    lib.xkb_keymap_new_from_names.restype = ctypes.c_void_p
    lib.xkb_keymap_new_from_names.argtypes = [ctypes.c_void_p, ctypes.POINTER(_RuleNames), ctypes.c_int]
    for f in ("xkb_keymap_min_keycode", "xkb_keymap_max_keycode"):
        getattr(lib, f).restype = ctypes.c_uint32
        getattr(lib, f).argtypes = [ctypes.c_void_p]
    lib.xkb_keymap_num_levels_for_key.restype = ctypes.c_uint32
    lib.xkb_keymap_num_levels_for_key.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32]
    lib.xkb_keymap_key_get_syms_by_level.restype = ctypes.c_int
    lib.xkb_keymap_key_get_syms_by_level.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32,
                                                     ctypes.c_uint32, ctypes.POINTER(ctypes.POINTER(ctypes.c_uint32))]
    lib.xkb_keymap_key_get_mods_for_level.restype = ctypes.c_size_t
    lib.xkb_keymap_key_get_mods_for_level.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32,
                                                      ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32), ctypes.c_size_t]
    lib.xkb_keymap_mod_get_index.restype = ctypes.c_uint32
    lib.xkb_keymap_mod_get_index.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
    lib.xkb_keysym_to_utf32.restype = ctypes.c_uint32
    lib.xkb_keysym_to_utf32.argtypes = [ctypes.c_uint32]
    lib.xkb_keymap_unref.argtypes = [ctypes.c_void_p]
    lib.xkb_context_unref.argtypes = [ctypes.c_void_p]

    lay = _layout()
    names = _RuleNames(b"evdev", lay["model"].encode(), lay["layout"].encode(), lay["variant"].encode(),
                       lay["options"].encode())
    ctx = lib.xkb_context_new(0)
    keymap = lib.xkb_keymap_new_from_names(ctx, ctypes.byref(names), 0)
    if not keymap:
        lib.xkb_context_unref(ctx)
        raise RuntimeError(f"no keymap for {lay}")
    shift = 1 << lib.xkb_keymap_mod_get_index(keymap, b"Shift")
    level3 = 1 << lib.xkb_keymap_mod_get_index(keymap, b"Mod5")
    out: dict[str, tuple[int, bool, bool]] = {}
    try:
        for kc in range(lib.xkb_keymap_min_keycode(keymap), lib.xkb_keymap_max_keycode(keymap) + 1):
            for level in range(lib.xkb_keymap_num_levels_for_key(keymap, kc, 0)):
                syms = ctypes.POINTER(ctypes.c_uint32)()
                n = lib.xkb_keymap_key_get_syms_by_level(keymap, kc, 0, level, ctypes.byref(syms))
                if n != 1:
                    continue
                u = lib.xkb_keysym_to_utf32(syms[0])
                if not u:
                    continue
                masks = (ctypes.c_uint32 * 8)()
                m = lib.xkb_keymap_key_get_mods_for_level(keymap, kc, 0, level, masks, 8)
                if not m:
                    continue
                mask = min(masks[:m], key=lambda x: bin(x).count("1"))
                if mask & ~(shift | level3):
                    continue
                if kc - 8 > 255:          # beyond the keys our keyboard has
                    continue
                ch = chr(u)
                cand = (kc - 8, bool(mask & shift), bool(mask & level3))
                if ch not in out or (cand[1] + cand[2]) < (out[ch][1] + out[ch][2]):
                    out[ch] = cand
    finally:
        lib.xkb_keymap_unref(keymap)
        lib.xkb_context_unref(ctx)
    out.setdefault("\n", (28, False, False))
    out.setdefault("\t", (15, False, False))
    return out


# ---------------------------------------------------------------- the backend

class KdeInput:
    def __init__(self):
        self._kbd: _Device | None = None
        self._mouse: _Device | None = None
        self._chars: dict | None = None
        self._wheel = 0            # hi-res units not yet a whole notch
        self._lock = threading.Lock()

    def _keyboard(self) -> _Device:
        if self._kbd is None:
            self._kbd = _Device("CyanManager keyboard", list(range(1, 256)), [])
        return self._kbd

    def _pointer(self) -> _Device:
        if self._mouse is None:
            self._mouse = _Device("CyanManager mouse", [BTN_LEFT, BTN_RIGHT, BTN_MIDDLE],
                                  [REL_X, REL_Y, REL_WHEEL, REL_HWHEEL, REL_WHEEL_HI_RES])
        return self._mouse

    def close(self) -> None:
        for d in (self._kbd, self._mouse):
            if d is not None:
                d.close()
        self._kbd = self._mouse = None

    # ------------------------------------------------------------ the mouse

    def move(self, dx: int, dy: int) -> None:
        with self._lock:
            self._pointer().emit([(EV_REL, REL_X, int(dx)), (EV_REL, REL_Y, int(dy))])

    def click(self, button: str = "left") -> None:
        btn = {"left": BTN_LEFT, "right": BTN_RIGHT, "middle": BTN_MIDDLE}.get(button, BTN_LEFT)
        with self._lock:
            p = self._pointer()
            p.emit([(EV_KEY, btn, 1)])
            p.emit([(EV_KEY, btn, 0)])

    def scroll(self, steps: float) -> None:
        """Parts of a notch too (the phone's strip sends 0.3...): the hi-res wheel scrolls
        smoothly by them, and the plain one by each whole notch they add up to."""
        hi = round(steps * WHEEL_DELTA)
        if not hi:
            return
        with self._lock:
            self._wheel += hi
            notches = int(self._wheel / WHEEL_DELTA)
            self._wheel -= notches * WHEEL_DELTA
            events = [(EV_REL, REL_WHEEL_HI_RES, hi)] + ([(EV_REL, REL_WHEEL, notches)] if notches else [])
            self._pointer().emit(events)

    # ------------------------------------------------------------ the keyboard

    def _tap(self, codes: list[int]) -> None:
        """Press these in order, release them in reverse."""
        k = self._keyboard()
        for c in codes:
            k.emit([(EV_KEY, c, 1)])
        for c in reversed(codes):
            k.emit([(EV_KEY, c, 0)])
        time.sleep(0.004)

    def _code(self, name: str) -> int:
        if name in KEYS:
            return KEYS[name][0]
        if name in LETTERS:
            return LETTERS[name]
        if name in DIGITS:
            return DIGITS[name]
        hit = self._char_map().get(name)
        if hit:
            return hit[0]
        raise ValueError(f"no key {name!r}")

    def press(self, key: str) -> None:
        codes = [self._code(p) for p in split_chord(key)]
        with self._lock:
            self._tap(codes)

    def _char_map(self) -> dict:
        if self._chars is None:
            self._chars = char_map()
        return self._chars

    def type_text(self, text: str) -> None:
        chars = self._char_map()
        with self._lock:
            for ch in text:
                hit = chars.get(ch)
                if hit is None:
                    log.info("typing: %r is not in the keyboard layout", ch)
                    continue
                code, shift, altgr = hit
                self._tap(([KEY_LEFTSHIFT] if shift else []) + ([KEY_RIGHTALT] if altgr else []) + [code])

    # ------------------------------------------------------------ screenshots

    def screenshot(self, window: bool = False) -> None:
        args = ["spectacle", "-b", "-a", "-c"] if window else ["spectacle", "-r"]
        subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
