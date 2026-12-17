"""The programs that can play media now, and telling one of them to play, pause,
skip: Windows' media sessions (the ones its volume flyout shows), through WinRT.

The same as linux_kde/media.py: players() lists them, command() sends one
PlayPause, Next or Previous. A player's id is its session's app id (AUMID), "#n" added
for an app's further sessions.
"""
from __future__ import annotations

import asyncio

from winrt.windows.media.control import (
    GlobalSystemMediaTransportControlsSessionManager as Manager,
    GlobalSystemMediaTransportControlsSessionPlaybackStatus as Status,
)

TIMEOUT = 2.0
COMMANDS = {"PlayPause", "Next", "Previous"}
_ORDER = {"Playing": 0, "Paused": 1}
# App ids that are not a name (Firefox's is a hash of its install folder).
_KNOWN = {"308046B0AF4A39CB": "Firefox", "MSEdge": "Edge", "Chrome": "Chrome"}


def _status(s) -> str:
    return "Playing" if s == Status.PLAYING else "Paused" if s == Status.PAUSED else "Stopped"


def _pretty(app_id: str) -> str:
    """'Spotify.exe' -> 'Spotify', 'Microsoft.ZuneMusic_8wekyb3d8bbwe!Microsoft.ZuneMusic' -> 'ZuneMusic'."""
    if app_id in _KNOWN:
        return _KNOWN[app_id]
    name = app_id.rsplit("!", 1)[-1].rsplit("\\", 1)[-1]
    name = name[:-4] if name.lower().endswith(".exe") else name
    return name.rsplit(".", 1)[-1] or app_id


async def _sessions() -> list[tuple[str, object]]:
    """(id, session) for each: its app id, with "#2", "#3"... for an app's further sessions
    (a browser may give each tab its own)."""
    out, seen = [], {}
    for s in (await Manager.request_async()).get_sessions():
        app = s.source_app_user_model_id
        seen[app] = seen.get(app, 0) + 1
        out.append((app if seen[app] == 1 else f"{app}#{seen[app]}", s))
    return out


async def _players() -> list[dict]:
    out = []
    for sid, s in await _sessions():
        app = s.source_app_user_model_id
        try:
            props = await s.try_get_media_properties_async()
            title, artist = props.title or "", props.artist or ""
        except Exception:
            title = artist = ""
        out.append({"id": sid, "name": _pretty(app), "status": _status(s.get_playback_info().playback_status),
                    "title": title, "artist": artist})
    return sorted(out, key=lambda p: _ORDER.get(p["status"], 2))


async def _command(player: str, command: str) -> None:
    for sid, s in await _sessions():
        if sid == player:
            ok = await {"PlayPause": s.try_toggle_play_pause_async, "Next": s.try_skip_next_async,
                        "Previous": s.try_skip_previous_async}[command]()
            if not ok:
                raise RuntimeError(f"{player} refused {command}")
            return
    raise ValueError(f"no such player: {player!r}")


def players() -> list[dict]:
    """Every player now: [{"id", "name", "status": Playing | Paused | Stopped, "title", "artist"}],
    playing first, then paused."""
    return asyncio.run(asyncio.wait_for(_players(), TIMEOUT))


def command(player: str, command: str) -> None:
    """Tell one player (an id from players()) to PlayPause, Next or Previous."""
    if command not in COMMANDS:
        raise ValueError(f"no such command: {command!r}")
    asyncio.run(asyncio.wait_for(_command(player, command), TIMEOUT))
