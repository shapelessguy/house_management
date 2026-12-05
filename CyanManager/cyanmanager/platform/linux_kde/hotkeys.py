"""Global hotkeys on KDE Plasma, through its own shortcut service (kglobalaccel, on D-Bus).

No helper program: the chords are registered as the actions of a component named
"cyanmanager", so they also show in System Settings > Shortcuts > CyanManager.
KWin grabs the keys and kglobalaccel signals globalShortcutPressed to whoever
listens. Each action is named after its chord (ctrl_alt_num6): changing a binding's
chord is a new action, and NoAutoloading makes the profile's chord win over any
saved one.

kglobalaccel keeps a key grabbed after the program that took it exits, which would
leave that key dead; so release() runs at exit, and bind() drops whatever of ours
is left from a run that crashed.

A key already in one of the user's KDE shortcuts is left alone, but for Plasma's own
volume keys (BORROWABLE): a profile binding VolumeUp means it, as on Windows, where a
hotkey takes the volume keys from the system. Those are borrowed -- Plasma's shortcut
emptied, and given back (borrowed.py) once no binding wants the key, and at exit.
"""
from __future__ import annotations

import asyncio
import atexit
import logging
import threading
from typing import Callable, Mapping

from dbus_next import Message, MessageType
from dbus_next.aio import MessageBus

from cyanmanager.services.hotkeys.keys import Chord
from .borrowed import Borrowed

log = logging.getLogger(__name__)

SERVICE = "org.kde.kglobalaccel"
PATH = "/kglobalaccel"
IFACE = "org.kde.KGlobalAccel"
COMPONENT_IFACE = "org.kde.kglobalaccel.Component"
COMPONENT = "cyanmanager"
COMPONENT_NAME = "CyanManager"
SET_PRESENT, NO_AUTOLOADING = 2, 4
# KDE's own actions a binding may take the key from: (component, action)
BORROWABLE = {("kmix", "increase_volume"), ("kmix", "decrease_volume"), ("kmix", "mute")}

# Qt::Key values (qnamespace.h)
_MOD = {"Shift": 0x02000000, "Ctrl": 0x04000000, "Alt": 0x08000000, "Meta": 0x10000000}
_KEYPAD = 0x20000000
QT_KEYS: dict[str, int] = {
    **{chr(c): c for c in range(ord("A"), ord("Z") + 1)},
    **{str(n): 0x30 + n for n in range(10)},
    **{f"F{n}": 0x01000030 + n - 1 for n in range(1, 25)},
    **{f"Num{n}": _KEYPAD | (0x30 + n) for n in range(10)},
    "NumAdd": _KEYPAD | 0x2B, "NumSubtract": _KEYPAD | 0x2D, "NumMultiply": _KEYPAD | 0x2A,
    "NumDivide": _KEYPAD | 0x2F, "NumDecimal": _KEYPAD | 0x2E, "NumEnter": _KEYPAD | 0x01000005,
    "Space": 0x20, "Escape": 0x01000000, "Tab": 0x01000001, "Backspace": 0x01000003, "Enter": 0x01000004,
    "Insert": 0x01000006, "Delete": 0x01000007, "Pause": 0x01000008, "Print": 0x01000009,
    "Home": 0x01000010, "End": 0x01000011, "Left": 0x01000012, "Up": 0x01000013, "Right": 0x01000014,
    "Down": 0x01000015, "PageUp": 0x01000016, "PageDown": 0x01000017, "ScrollLock": 0x01000026,
    "VolumeDown": 0x01000070, "VolumeMute": 0x01000071, "VolumeUp": 0x01000072,
    "MediaPlay": 0x01000086, "MediaStop": 0x01000081, "MediaPrevious": 0x01000082, "MediaNext": 0x01000083,
    "Minus": 0x2D, "Equal": 0x3D, "Comma": 0x2C, "Period": 0x2E, "Slash": 0x2F, "Semicolon": 0x3B,
    "Quote": 0x27, "BracketLeft": 0x5B, "BracketRight": 0x5D, "Backslash": 0x5C, "Backquote": 0x60,
}


def qt_key(chord: Chord) -> int:
    code = QT_KEYS[chord.key]
    for m in chord.modifiers:
        code |= _MOD[m]
    return code


class KdeHotkeys:
    def __init__(self, timeout: float = 20.0, borrowed: Borrowed | None = None):
        self.timeout = timeout
        self.borrowed = borrowed or Borrowed()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._bus: MessageBus | None = None
        self._on_press: Callable[[str], None] | None = None
        self._held: set[str] = set()
        self._lock = threading.Lock()

    # ------------------------------------------------------------ D-Bus plumbing

    def _start(self) -> None:
        if self._bus is not None:
            return
        self._loop = asyncio.new_event_loop()
        threading.Thread(target=self._loop.run_forever, name="kglobalaccel", daemon=True).start()
        self._bus = self._sync(self._connect())
        atexit.register(self.release)

    def _sync(self, coro):
        return asyncio.run_coroutine_threadsafe(coro, self._loop).result(self.timeout)

    async def _connect(self) -> MessageBus:
        bus = await MessageBus().connect()
        bus.add_message_handler(self._on_message)
        await bus.call(Message(destination="org.freedesktop.DBus", path="/org/freedesktop/DBus",
                               interface="org.freedesktop.DBus", member="AddMatch", signature="s",
                               body=[f"type='signal',interface='{COMPONENT_IFACE}',member='globalShortcutPressed'"]))
        return bus

    def _on_message(self, msg: Message):
        if (msg.message_type == MessageType.SIGNAL and msg.member == "globalShortcutPressed"
                and msg.body and msg.body[0] == COMPONENT and msg.body[1] in self._held and self._on_press):
            try:
                self._on_press(msg.body[1])
            except Exception:
                log.exception("hotkey press handler failed")
        return None

    async def _call(self, member: str, signature: str = "", body=(), path: str = PATH, iface: str = IFACE):
        reply = await self._bus.call(Message(destination=SERVICE, path=path, interface=iface, member=member,
                                             signature=signature, body=list(body)))
        if reply.message_type == MessageType.ERROR:
            raise RuntimeError(f"kglobalaccel {member}: {reply.error_name} {reply.body}")
        return reply.body

    @staticmethod
    def _action_id(cid: str, label: str = "") -> list[str]:
        return [COMPONENT, cid, COMPONENT_NAME, label or cid]

    async def _ours(self) -> list[str]:
        """The actions kglobalaccel holds for our component (left by an earlier run too)."""
        try:
            path = (await self._call("getComponent", "s", [COMPONENT]))[0]
            return list((await self._call("shortcutNames", path=path, iface=COMPONENT_IFACE))[0])
        except RuntimeError:
            return []   # no component yet

    async def _holders(self, code: int) -> list:
        try:
            return [i for i in (await self._call("getGlobalShortcutsByKey", "i", [code]))[0] if i[2] != COMPONENT]
        except RuntimeError:
            return []

    async def _owner(self, code: int) -> str:
        for action, action_name, comp, comp_name, *_ in await self._holders(code):
            return f"{action_name or action} ({comp_name or comp})"
        return ""

    async def _borrow(self, code: int) -> None:
        """Take the key from Plasma's own volume shortcuts, if they hold it."""
        for action, action_name, comp, comp_name, _ctx, _ctx_name, keys, *_ in await self._holders(code):
            if (comp, action) not in BORROWABLE:
                continue
            aid = [comp, action, comp_name, action_name]
            self.borrowed.keep(f"kglobalaccel/{comp}/{action}", {"id": aid, "keys": list(keys)})
            await self._call("setForeignShortcut", "asai", [aid, []])

    async def _give_back(self, keep: set[int] = frozenset()) -> None:
        """Plasma's shortcuts back, but those whose key a binding still holds."""
        for k in self.borrowed.keys("kglobalaccel/"):
            b = self.borrowed.get(k) or {}
            if keep & set(b.get("keys", [])):
                continue
            try:
                await self._call("setForeignShortcut", "asai", [b["id"], b["keys"]])
            except (RuntimeError, KeyError):
                # kept: at logout kglobalaccel may be gone before us; the next run gives it back
                log.exception("could not give back %s (the next run will)", k)
                continue
            self.borrowed.give_back(k)

    async def _bind(self, chords: Mapping[str, Chord], labels: Mapping[str, str]) -> dict[str, str | None]:
        for cid in await self._ours():
            if cid not in chords:
                await self._call("unRegister", "as", [self._action_id(cid)])
        result: dict[str, str | None] = {}
        held = set()
        for cid, chord in chords.items():
            if chord.key not in QT_KEYS:
                result[cid] = f"{chord.key} cannot be a KDE shortcut"
                continue
            code = qt_key(chord)
            aid = self._action_id(cid, f"{chord}: {labels.get(cid, '')}".rstrip(": "))
            # kglobalaccel lets a second component take a key already in use, and then both
            # fire: the user's KDE shortcuts come first, so a key in use is left alone
            await self._borrow(code)
            who = await self._owner(code)
            if who:
                result[cid] = f"taken by {who}"
                if cid in await self._ours():
                    await self._call("unRegister", "as", [aid])
                continue
            await self._call("doRegister", "as", [aid])
            got = (await self._call("setShortcutKeys", "asa(ai)u", [aid, [[[code]]], SET_PRESENT | NO_AUTOLOADING]))[0]
            if any(seq and seq[0] == code for (seq,) in got):
                result[cid] = None
                held.add(cid)
            else:
                who = await self._owner(code)
                result[cid] = f"taken by {who}" if who else "KDE refused it"
                await self._call("unRegister", "as", [aid])
        self._held = held
        await self._give_back({qt_key(chords[c]) for c in held})
        return result

    async def _release(self) -> None:
        for cid in await self._ours():
            await self._call("unRegister", "as", [self._action_id(cid)])
        self._held = set()
        await self._give_back()

    # ------------------------------------------------------------ HotkeyBackend

    def bind(self, chords, labels, on_press):
        with self._lock:
            self._start()
            self._on_press = on_press
            return self._sync(self._bind(dict(chords), dict(labels)))

    def release(self) -> None:
        with self._lock:
            if self._bus is None:
                return
            try:
                self._sync(self._release())
            except Exception:
                log.exception("releasing the hotkeys failed")
