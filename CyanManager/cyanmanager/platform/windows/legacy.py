"""Profiles of the old Windows-only CyanManager, read as they are, on any OS.

An old application entry ({window_kw, excluded_kw, window_props, proc_name,
proc_type, path, arguments, runas, startup}) becomes the Windows half of a new
one: its program (path, arguments, proc_name) the Start of each OS, its window
keywords the window matcher. A Python script is the same script on Linux too
(python3 <file name> <arguments>: the folder is set there). The old window
position is kept as `legacy_window_props`. Old hotkeys ({key: <virtual-key code>,
modifiers: <bits>, function}) become key chords.

Pure: no Windows API, so a Linux machine opens the old profiles too.
"""
from __future__ import annotations

import ntpath
import shlex

from cyanmanager.services.hotkeys.keys import ChordError
from cyanmanager.core.models import AppDefinition, LaunchSpec, Matcher, keywords_regex
from .keys import from_vk

OLD_KEYS = {"window_kw", "excluded_kw", "window_props", "proc_name", "proc_type", "path", "arguments", "runas"}
_PYTHON = {"windows": "python"}      # elsewhere: python3


def is_old(entry: dict) -> bool:
    return "match" not in entry and bool(OLD_KEYS & entry.keys())


def _args(s: str) -> list[str]:
    try:
        return shlex.split(s, posix=False)
    except ValueError:
        return s.split()


def upgrade_app(entry: dict) -> dict:
    if not is_old(entry):
        return _upgrade_match(entry)
    kind = entry.get("proc_type", "exe")
    path = entry.get("path", "")
    args = _args(entry.get("arguments", ""))
    include, exclude = list(entry.get("window_kw", [])), list(entry.get("excluded_kw", []))

    match: dict[str, Matcher] = {}
    launch: dict[str, LaunchSpec] = {}
    windows_m = Matcher(title=keywords_regex(include, exclude))
    if kind == "python":
        script = ntpath.basename(path) or entry.get("proc_name", "")
        match["windows"], match["linux"] = windows_m, Matcher(**windows_m.to_dict())
        launch["windows"] = LaunchSpec(command=["python", path, *args], cwd=ntpath.dirname(path))
        launch["linux"] = LaunchSpec(command=["python3", script, *args])   # the same script, wherever it runs
    else:
        process = entry.get("proc_name", "") or ("chrome.exe" if kind == "chrome" else "")
        match["windows"] = windows_m
        if path.startswith("app:"):
            launch["windows"] = LaunchSpec(entry=path[len("app:"):], process=process)   # a Start menu name
        elif path:
            launch["windows"] = LaunchSpec(command=[path, *args], cwd=ntpath.dirname(path),
                                           elevated=bool(entry.get("runas")),
                                           process="" if ntpath.basename(path).casefold() == process.casefold() else process)
        elif process:
            launch["windows"] = LaunchSpec(process=process)

    new = AppDefinition(name="", match=match, launch=launch, startup=bool(entry.get("startup", False)))
    out = new.to_dict()
    if entry.get("window_props"):
        out["legacy_window_props"] = entry["window_props"]
    return out


def _upgrade_match(entry: dict) -> dict:
    """An entry saved when the matcher held the process / command line: those are the program's."""
    match = entry.get("match") or {}
    if not any(m.get("process") or m.get("cmdline_contains") for m in match.values()):
        return entry
    out = {**entry, "launch": {k: dict(v) for k, v in (entry.get("launch") or {}).items()}}
    for os_key, m in match.items():
        spec = out["launch"].setdefault(os_key, {})
        if m.get("process") and not spec.get("process"):
            spec["process"] = m["process"]
        if m.get("cmdline_contains") and not spec.get("command"):
            spec["command"] = [_PYTHON.get(os_key, "python3"), *m["cmdline_contains"].split()]
        if not (spec.get("entry") or spec.get("command") or spec.get("process")):
            del out["launch"][os_key]
    out["match"] = {k: {x: y for x, y in m.items() if x not in ("process", "cmdline_contains")} for k, m in match.items()}
    return out


def upgrade_hotkey(entry: dict) -> dict:
    """An old profile's {key: <virtual-key code>, modifiers: <bits>, function} as a binding."""
    if not isinstance(entry, dict) or "function" not in entry or "keys" in entry:
        return entry
    try:
        keys = str(from_vk(entry.get("key", 0), entry.get("modifiers", 0)))
    except (ChordError, TypeError, ValueError):
        keys = f"VK{entry.get('key')}"     # shown as invalid, to be set again
    return {"keys": keys, "action": str(entry["function"]), "args": {}, "enabled": True}


# the old CyanManager's threads -> this version's services
OLD_SERVICES = {
    "3RVX - Volume": "Volume", "API Server (port 10000)": "API Server", "Cyan Launcher Manager": "Cyan Launcher",
    "PC - connected devices": "PC devices", "STT service": "STT",
}


def upgrade_threads(threads: dict, services: dict) -> dict:
    """{"threads": {<old name>: {"enabled", "parameters"}}} -> "services" ({"enabled",
    "settings"}), under this version's names; what "services" already says stays."""
    out = dict(services or {})
    for old, t in (threads or {}).items():
        if not isinstance(t, dict):
            continue
        name = OLD_SERVICES.get(old, old)
        if name in out:
            continue
        entry = {"enabled": bool(t.get("enabled", False))}
        if t.get("parameters"):
            entry["settings"] = dict(t["parameters"])
        out[name] = entry
    return out


def upgrade_profile(data: dict) -> dict:
    """A profile file as read -> as this version keeps it (ports.Platform.upgrade_profile)."""
    data = dict(data)
    if "threads" in data:
        data["services"] = upgrade_threads(data.pop("threads"), data.get("services"))
    data["applications"] = {n: upgrade_app(e) for n, e in (data.get("applications") or {}).items()}
    if "hotkeys" in data:
        data["hotkeys"] = [upgrade_hotkey(h) for h in data.get("hotkeys") or []]
    return data
