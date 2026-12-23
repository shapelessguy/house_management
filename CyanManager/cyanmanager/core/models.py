"""What CyanManager knows about displays, windows, processes and applications.

Plain data, the same on every OS: a platform backend fills these in, the core
only reads them. Coordinates are the desktop's logical pixels (what the OS uses
to place windows), with the origin at the top-left of the whole desktop.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field, asdict
from enum import StrEnum
from typing import Any


@dataclass(frozen=True)
class Rect:
    x: int
    y: int
    width: int
    height: int

    @property
    def center(self) -> tuple[float, float]:
        return self.x + self.width / 2, self.y + self.height / 2

    def contains(self, px: float, py: float) -> bool:
        return self.x <= px < self.x + self.width and self.y <= py < self.y + self.height

    @property
    def empty(self) -> bool:
        return self.width <= 0 or self.height <= 0

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Rect":
        return cls(int(d["x"]), int(d["y"]), int(d["width"]), int(d["height"]))


@dataclass(frozen=True)
class Display:
    """A screen. `id` stays the same when the screen moves to another port or OS
    (built from the monitor's maker, model and serial number); `connector` is
    what the OS calls it now (DP-2, \\\\.\\DISPLAY1)."""
    id: str
    connector: str
    name: str          # human readable: maker and model
    rect: Rect
    scale: float = 1.0
    primary: bool = False
    work_area: Rect | None = None   # without panels/taskbar, when the OS says

    def to_dict(self) -> dict:
        return {**asdict(self), "rect": self.rect.to_dict(),
                "work_area": self.work_area.to_dict() if self.work_area else None}


@dataclass(frozen=True)
class VirtualDesktop:
    """A virtual desktop (workspace): Ctrl+F<number> on KDE, Win+Ctrl+arrows on Windows.
    Profiles refer to it by `number` (1, 2, 3...): `id` is the OS's own and differs per machine."""
    id: str
    number: int
    name: str

    def to_dict(self) -> dict:
        return asdict(self)


class WindowState(StrEnum):
    NORMAL = "normal"
    MAXIMIZED = "maximized"
    MINIMIZED = "minimized"
    FULLSCREEN = "fullscreen"
    CLOSED = "closed"       # a layout's only: applied, the application's windows are closed (it stays in the tray...)


@dataclass(frozen=True)
class WindowInfo:
    """An application's top-level window.

    `app_id` is how the OS names the program behind it: on Linux the desktop
    entry (org.mozilla.firefox), on Windows the AppUserModelID or the exe name.
    """
    id: str
    title: str
    app_id: str
    pid: int
    rect: Rect
    connector: str | None = None       # the display the OS says it is on (Display.connector)
    display_id: str | None = None      # filled by the core from connector/position
    state: WindowState = WindowState.NORMAL
    in_taskbar: bool = True
    active: bool = False
    desktop_ids: tuple[str, ...] = ()  # the virtual desktops it is on; empty: on all of them
    on_top: bool = False     # kept above the other windows (keep above / topmost)
    process_name: str = ""   # filled by the scanner from the process list
    exe: str = ""            # the program's file, likewise

    def to_dict(self) -> dict:
        return {**asdict(self), "rect": self.rect.to_dict(), "state": str(self.state),
                "desktop_ids": list(self.desktop_ids)}


@dataclass(frozen=True)
class ProcessInfo:
    pid: int
    name: str
    exe: str = ""
    cmdline: tuple[str, ...] = ()
    ppid: int = 0                    # the process that started it

    def to_dict(self) -> dict:
        return {**asdict(self), "cmdline": list(self.cmdline)}


@dataclass(frozen=True)
class InstalledApp:
    """An application the OS knows how to start: a .desktop entry on Linux,
    a Start menu entry on Windows. `id` is what WindowInfo.app_id calls it."""
    id: str
    name: str
    command: str = ""
    icon: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


# ---------------------------------------------------------------- applications

@dataclass
class Matcher:
    """Which of an application's windows are its own, on one OS. Its processes come
    from its program (LaunchSpec, program.py); these only add to that: a window whose
    app id is this one (a flatpak, whose processes are hidden), and title keywords to
    pick among the windows (one browser, several web apps), as the old window_kw."""
    app_id: str = ""                 # WindowInfo.app_id, case-insensitive
    title: str = ""                  # a regular expression the window's title has to match ("": any)

    @property
    def empty(self) -> bool:
        return not (self.app_id or self.title)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Matcher":
        title = d.get("title")
        if title is None:   # saved as keywords: all of these in the title, none of those
            title = keywords_regex(d.get("title_include") or [], d.get("title_exclude") or [])
        return cls(app_id=d.get("app_id", ""), title=str(title))


_SPECIAL = re.compile(r"([.^$*+?()\[\]{}|\\])")


def keywords_regex(include: list[str], exclude: list[str] = ()) -> str:
    """The old keywords (window_kw, excluded_kw) as one title regex."""
    lit = lambda k: _SPECIAL.sub(r"\\\1", k)
    include, exclude = [k for k in include if k], [k for k in exclude if k]
    if not (include or exclude):
        return ""
    if len(include) == 1 and not exclude:
        return lit(include[0])
    return "^" + "".join(f"(?=.*{lit(k)})" for k in include) + "".join(f"(?!.*{lit(k)})" for k in exclude)


@dataclass
class LaunchSpec:
    """The application's program on one OS, as the old path + arguments + proc_name:
    what Start runs, and what is looked for to tell it is running (program.py).
    An installed entry (InstalledApp.id) or a command line; `process` names the
    process it runs as, when the command does not say it. `stop`: a command Stop runs
    instead of ending its processes (wsl --shutdown, a script's --close...). `port`: the TCP
    port of this PC it listens on once it is ready (an SSH tunnel: connected, not only started)."""
    entry: str = ""
    command: list[str] = field(default_factory=list)
    cwd: str = ""
    elevated: bool = False
    process: str = ""
    args: list[str] = field(default_factory=list)   # given to an installed entry (a folder to open...)
    stop: list[str] = field(default_factory=list)
    port: int = 0

    @property
    def empty(self) -> bool:
        return not (self.entry or self.command)

    def to_dict(self) -> dict:
        d = asdict(self)
        if not self.stop:       # saved only when set: profiles without it stay as they were
            del d["stop"]
        if not self.port:
            del d["port"]
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "LaunchSpec":
        return cls(entry=d.get("entry", ""), command=list(d.get("command", [])),
                   cwd=d.get("cwd", ""), elevated=bool(d.get("elevated", False)), process=d.get("process", ""),
                   args=list(d.get("args", [])), stop=list(d.get("stop", [])), port=int(d.get("port") or 0))


@dataclass
class AppPlacement:
    """Where an application's window belongs: the virtual desktops it is on (by number,
    Ctrl+F<n>; empty: every desktop), a display, a rectangle relative to that display's
    top-left corner (logical pixels, frame included), a state, and whether it stays on top
    of the other windows. `enabled`: placed by "Apply layout"."""
    display_id: str
    rect: Rect
    desktops: tuple[int, ...] = (1,)
    state: WindowState = WindowState.NORMAL
    enabled: bool = True
    on_top: bool = False

    @property
    def all_desktops(self) -> bool:
        return not self.desktops

    def to_dict(self) -> dict:
        return {"desktops": list(self.desktops), "display_id": self.display_id, "rect": self.rect.to_dict(),
                "state": str(self.state), "enabled": self.enabled, "on_top": self.on_top}

    @classmethod
    def from_dict(cls, d: dict) -> "AppPlacement":
        if "desktops" in d:
            desktops = d["desktops"] or ()
        else:  # saved before an application could be on several: "desktop": n, or null for all
            desktops = () if d.get("desktop", 1) is None else (d.get("desktop", 1),)
        return cls(display_id=str(d["display_id"]), rect=Rect.from_dict(d["rect"]),
                   desktops=tuple(sorted({int(n) for n in desktops})),
                   state=WindowState(d.get("state", "normal")), enabled=bool(d.get("enabled", True)),
                   on_top=bool(d.get("on_top", False)))


@dataclass
class AppDefinition:
    """An application of the profile. `match`, `launch`, where its window goes
    (`placements`), whether it starts with CyanManager (`startups`) and whether it is in
    Monitoring's top row (`monitors`) are per OS ("linux",
    "windows"): the same profile serves both, each OS set on its own. Keys this version does not know
    (window placement, added later) are kept in `extra` and saved back. `custom`: defined
    by hand (a script, a program not running), not taken from an open window."""
    name: str
    match: dict[str, Matcher] = field(default_factory=dict)
    launch: dict[str, LaunchSpec] = field(default_factory=dict)
    startups: dict[str, bool] = field(default_factory=dict)
    placements: dict[str, AppPlacement | None] = field(default_factory=dict)
    custom: bool = False
    icon: str = ""                   # its own icon: a PNG's file name in <config_dir>/configurations/icons
    # its icon in Monitoring's top row (per OS): running or not, a click turns it on / off
    monitors: dict[str, bool] = field(default_factory=dict)
    extra: dict[str, Any] = field(default_factory=dict)

    def matcher(self, os_key: str) -> Matcher:
        return self.match.get(os_key) or Matcher()

    def launcher(self, os_key: str) -> LaunchSpec:
        return self.launch.get(os_key) or LaunchSpec()

    # "*": every OS without its own (a profile saved before these were per OS, for an
    # application with no program for any OS yet). A monitor profile's own layout is
    # "<os>@<profile>" (core/layout.py's layout_key): its placements alone, no fallback.
    def placement_on(self, os_key: str) -> AppPlacement | None:
        if "@" in os_key:
            return self.placements.get(os_key)
        return self.placements[os_key] if os_key in self.placements else self.placements.get("*")

    def set_placement(self, os_key: str, placement: AppPlacement | None) -> None:
        if placement is None and ("@" in os_key or "*" not in self.placements):
            self.placements.pop(os_key, None)
        else:
            self.placements[os_key] = placement     # None kept: not the "*" one either

    def startup_on(self, os_key: str) -> bool:
        return self.startups.get(os_key, self.startups.get("*", False))

    def set_startup(self, os_key: str, on: bool) -> None:
        self.startups[os_key] = bool(on)

    def monitor_on(self, os_key: str) -> bool:
        return self.monitors.get(os_key, self.monitors.get("*", False))

    def set_monitor(self, os_key: str, on: bool) -> None:
        self.monitors[os_key] = bool(on)

    def to_dict(self) -> dict:
        return {
            **self.extra,
            "match": {k: m.to_dict() for k, m in sorted(self.match.items())},
            "launch": {k: l.to_dict() for k, l in sorted(self.launch.items())},
            "startup": {k: v for k, v in sorted(self.startups.items())},
            "placement": {k: p.to_dict() if p else None for k, p in sorted(self.placements.items())},
            **({"custom": True} if self.custom else {}),
            **({"icon": self.icon} if self.icon else {}),
            **({"monitor": {k: v for k, v in sorted(self.monitors.items())}} if self.monitors else {}),
        }

    @classmethod
    def from_dict(cls, name: str, d: dict) -> "AppDefinition":
        known = {"match", "launch", "startup", "name", "placement", "custom", "icon", "monitor"}
        launch = {k: LaunchSpec.from_dict(v) for k, v in d.get("launch", {}).items()}
        match = {k: Matcher.from_dict(v) for k, v in d.get("match", {}).items()}
        # saved before they were per OS: one for all, each OS it has a program or matcher for
        # given its own copy (from then on set apart)
        oses = sorted(set(launch) | set(match)) or ["*"]
        st, pl = d.get("startup", False), d.get("placement")
        if isinstance(st, dict):
            startups = {str(k): bool(v) for k, v in st.items()}
        else:
            startups = {k: True for k in oses} if st else {}
        mo = d.get("monitor", False)
        if isinstance(mo, dict):
            monitors = {str(k): bool(v) for k, v in mo.items()}
        else:
            monitors = {k: True for k in oses} if mo else {}
        if not pl:
            placements = {}
        elif "display_id" in pl:
            placements = {k: AppPlacement.from_dict(pl) for k in oses}
        else:
            placements = {str(k): AppPlacement.from_dict(v) if v else None for k, v in pl.items()}
        return cls(
            name=name,
            match=match,
            launch=launch,
            startups=startups,
            placements=placements,
            custom=bool(d.get("custom", False)),
            icon=str(d.get("icon") or ""),
            monitors=monitors,
            extra={k: v for k, v in d.items() if k not in known},
        )


@dataclass
class TriggerSpec:
    """When a function runs by itself, on one OS: a Python file whose check() CyanManager
    calls every `interval` seconds while it runs (in a process of its own); when check()
    returns true the function's command runs, and polling starts again once it has ended."""
    script: str = ""
    interval: float = 5.0

    MIN_INTERVAL = 0.1

    @property
    def empty(self) -> bool:
        return not self.script.strip()

    def to_dict(self) -> dict:
        return {"script": self.script, "interval": self.interval}

    @classmethod
    def from_dict(cls, d: dict) -> "TriggerSpec":
        try:
            interval = float(d.get("interval", 5.0))
        except (TypeError, ValueError):
            raise ValueError(f"a trigger's interval is a number of seconds, not {d.get('interval')!r}") from None
        if interval < cls.MIN_INTERVAL:
            raise ValueError(f"a trigger's interval is at least {cls.MIN_INTERVAL} seconds")
        return cls(script=str(d.get("script") or "").strip(), interval=interval)


@dataclass
class FunctionDefinition:
    """A function of the profile: a command to run, per OS ("linux", "windows"), as an
    application's Start, but with no window, no process to follow, no placement. Run
    from the page, by a hotkey (RUN_FUNCTION), or by its trigger (per OS, TriggerSpec).
    Keys this version does not know are kept in `extra` and saved back."""
    name: str
    description: str = ""
    run: dict[str, LaunchSpec] = field(default_factory=dict)
    trigger: dict[str, TriggerSpec] = field(default_factory=dict)
    extra: dict[str, Any] = field(default_factory=dict)

    def launcher(self, os_key: str) -> LaunchSpec:
        return self.run.get(os_key) or LaunchSpec()

    def trigger_on(self, os_key: str) -> TriggerSpec | None:
        t = self.trigger.get(os_key)
        return None if t is None or t.empty else t

    def to_dict(self) -> dict:
        d = {**self.extra, "description": self.description,
             "run": {k: l.to_dict() for k, l in sorted(self.run.items())}}
        trig = {k: t.to_dict() for k, t in sorted(self.trigger.items()) if not t.empty}
        if trig:
            d["trigger"] = trig
        return d

    @classmethod
    def from_dict(cls, name: str, d: dict) -> "FunctionDefinition":
        known = {"name", "description", "run", "trigger"}
        return cls(name=name, description=str(d.get("description", "")),
                   run={k: LaunchSpec.from_dict(v) for k, v in (d.get("run") or {}).items()},
                   trigger={k: TriggerSpec.from_dict(v) for k, v in (d.get("trigger") or {}).items() if v},
                   extra={k: v for k, v in d.items() if k not in known})


# ---------------------------------------------------------------- scan results

@dataclass(frozen=True)
class DesktopState:
    """What a desktop backend sees in one look."""
    displays: tuple[Display, ...]
    windows: tuple[WindowInfo, ...]
    desktops: tuple[VirtualDesktop, ...] = ()
    current_desktop: str | None = None


@dataclass(frozen=True)
class Snapshot:
    displays: tuple[Display, ...]
    windows: tuple[WindowInfo, ...]
    processes: tuple[ProcessInfo, ...]
    desktops: tuple[VirtualDesktop, ...] = ()
    current_desktop: str | None = None


@dataclass(frozen=True)
class AppStatus:
    name: str
    configured: bool                   # has a program or window matcher for this OS
    pids: tuple[int, ...]
    windows: tuple[WindowInfo, ...]
    exe: str = ""                      # where the running program's file is
    app_id: str = ""                   # its desktop entry / AppUserModelID (for its icon)

    @property
    def running(self) -> bool:
        return bool(self.pids or self.windows)

    def to_dict(self) -> dict:
        return {"name": self.name, "configured": self.configured, "running": self.running,
                "pids": list(self.pids), "windows": [w.to_dict() for w in self.windows],
                "exe": self.exe, "app_id": self.app_id}


@dataclass(frozen=True)
class ScanResult:
    displays: tuple[Display, ...]
    apps: tuple[AppStatus, ...]
    unmatched_windows: tuple[WindowInfo, ...]   # in the taskbar, of no application
    desktops: tuple[VirtualDesktop, ...] = ()
    current_desktop: str | None = None

    def to_dict(self) -> dict:
        return {"displays": [d.to_dict() for d in self.displays],
                "desktops": [d.to_dict() for d in self.desktops], "current_desktop": self.current_desktop,
                "apps": [a.to_dict() for a in self.apps],
                "unmatched_windows": [w.to_dict() for w in self.unmatched_windows]}
