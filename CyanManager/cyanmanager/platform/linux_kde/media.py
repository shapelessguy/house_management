"""The programs that can play media now, and telling one of them to play, pause,
skip: over D-Bus (MPRIS).

Every player (a browser, Spotify, VLC...) is an MPRIS service on the session bus,
org.mpris.MediaPlayer2.<name>. CyanHouse's PC tab lists them (players()) and
sends its play/pause, next and previous to the one picked there (command()),
rather than as media keys, which Plasma gives to a player of its own choosing.

Synchronous: each call opens the bus on a loop of its own (CyanHouse's /info
asks about once a second).
"""
from __future__ import annotations

import asyncio

from dbus_next import Message, MessageType
from dbus_next.aio import MessageBus

PREFIX = "org.mpris.MediaPlayer2."
ROOT = "org.mpris.MediaPlayer2"
PLAYER = "org.mpris.MediaPlayer2.Player"
PATH = "/org/mpris/MediaPlayer2"
TIMEOUT = 1.0
COMMANDS = {"PlayPause", "Next", "Previous"}
_ORDER = {"Playing": 0, "Paused": 1}


def _pretty(identity: str) -> str:
    """'Mozilla org.mozilla.firefox' -> 'Mozilla Firefox': a reverse-DNS word becomes its last part."""
    words = [w.rsplit(".", 1)[-1].capitalize() if "." in w else w for w in identity.split()]
    return " ".join(dict.fromkeys(words))


async def _get(bus: MessageBus, name: str, iface: str, prop: str):
    reply = await bus.call(Message(destination=name, path=PATH, interface="org.freedesktop.DBus.Properties",
                                   member="Get", signature="ss", body=[iface, prop]))
    if reply.message_type != MessageType.METHOD_RETURN:
        return None
    return reply.body[0].value


async def _players() -> list[dict]:
    bus = await MessageBus().connect()
    try:
        reply = await bus.call(Message(destination="org.freedesktop.DBus", path="/org/freedesktop/DBus",
                                       interface="org.freedesktop.DBus", member="ListNames"))
        out = []
        for name in sorted(n for n in reply.body[0] if n.startswith(PREFIX)):
            identity = await _get(bus, name, ROOT, "Identity")
            status = await _get(bus, name, PLAYER, "PlaybackStatus")
            meta = await _get(bus, name, PLAYER, "Metadata") or {}
            title = meta.get("xesam:title")
            artist = meta.get("xesam:artist")
            out.append({"id": name, "name": _pretty(identity or name[len(PREFIX):].split(".")[0]),
                        "status": status or "Stopped",
                        "title": title.value if title else "",
                        "artist": ", ".join(artist.value) if artist else ""})
        return sorted(out, key=lambda p: _ORDER.get(p["status"], 2))
    finally:
        bus.disconnect()


async def _command(player: str, command: str) -> None:
    bus = await MessageBus().connect()
    try:
        reply = await bus.call(Message(destination=player, path=PATH, interface=PLAYER, member=command))
        if reply.message_type != MessageType.METHOD_RETURN:
            raise RuntimeError(f"{player}: {reply.body[0] if reply.body else reply.error_name}")
    finally:
        bus.disconnect()


def players() -> list[dict]:
    """Every player now: [{"id": its bus name, "name", "status": Playing | Paused | Stopped,
    "title", "artist": what it plays ("" if it does not say)}] -- a browser is one player for
    all its tabs, the title says which tab it is on --
    the ones playing first, then the paused ones."""
    return asyncio.run(asyncio.wait_for(_players(), TIMEOUT))


def command(player: str, command: str) -> None:
    """Tell one player (an id from players()) to PlayPause, Next or Previous."""
    if not player.startswith(PREFIX) or command not in COMMANDS:
        raise ValueError(f"no such player or command: {player!r} {command!r}")
    asyncio.run(asyncio.wait_for(_command(player, command), TIMEOUT))
