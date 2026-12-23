"""What the core needs from the OS. Each platform (cyanmanager/platform/<name>)
implements these; the core never imports a platform, it is handed a `Platform`.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping, Protocol, Sequence

from .keys import Chord
from .models import DesktopState, Display, InstalledApp, LaunchSpec, ProcessInfo, Rect, WindowInfo, WindowState


class DesktopBackend(Protocol):
    """Screens and top-level application windows."""

    def displays(self) -> Sequence[Display]: ...

    def windows(self) -> Sequence[WindowInfo]: ...

    def snapshot(self) -> DesktopState:
        """Screens, windows and virtual desktops at once, consistent with each other."""
        ...

    def set_window(self, window_id: str, rect: Rect | None, state: WindowState | None,
                   activate: bool = False, desktop_ids: Sequence[str] | None = None,
                   on_top: bool | None = None) -> None:
        """Give a window this geometry (logical pixels, frame included), state, desktops and/or
        on-top flag (kept above the other windows).
        None leaves that part alone (state: normal if a rect is given); desktop_ids [] = all desktops."""
        ...

    def switch_desktop(self, desktop_id: str) -> None: ...

    def close_window(self, window_id: str) -> None:
        """Ask the window to close, as its close button does (the program may ask to save)."""
        ...

    def create_desktop(self, name: str) -> str:
        """Add a virtual desktop at the end; returns its id."""
        ...

    def set_display_order(self, connectors: Sequence[str]) -> None:
        """These screens first, in this order, the first one primary; the others keep their
        order after them. Where the OS has only a primary screen (Windows), the first one is it."""
        ...


class ProcessBackend(Protocol):
    def list_processes(self) -> Sequence[ProcessInfo]: ...

    def alive(self, pids: Sequence[int]) -> list[int]:
        """Those of these processes still running."""
        ...

    def terminate(self, pids: Sequence[int], timeout: float = 3.0) -> list[int]:
        """End them (politely, then by force after timeout); returns any still running."""
        ...

    def listening(self) -> set[int]:
        """The TCP ports something on this PC listens on."""
        ...


class ProgramRules(Protocol):
    """How this OS names files and programs, for telling a program's runs apart (program.py):
    the core compares paths and commands only through these."""

    def base_name(self, path: str) -> str:
        """A file's name as process names are compared (folder dropped, and whatever this OS
        ignores in a program's name: its case, an extension)."""
        ...

    def same_path(self, a: str, b: str) -> bool: ...

    def is_absolute(self, path: str) -> bool: ...

    def entry_command(self, command: str) -> list[str]:
        """The command an installed entry runs (InstalledApp.command), as words; [] if it does
        not say (the entry is then told by what its windows report)."""
        ...

    def is_interpreter(self, path: str) -> bool:
        """A program that runs scripts on this OS (python3, node...): the script is the app."""
        ...

    def is_script(self, path: str) -> bool:
        """A file this OS runs through an interpreter, by its name (foo.py)."""
        ...


class HotkeyBackend(Protocol):
    """Global key chords: how they are taken from the OS is the platform's business
    (a shortcut service, a keyboard hook, a helper program)."""

    def bind(self, chords: Mapping[str, "Chord"], labels: Mapping[str, str],
             on_press: Callable[[str], None]) -> Mapping[str, str | None]:
        """Hold exactly these chords (id -> chord), letting go of any other held before.
        labels: id -> what it does, for the OS's own shortcut lists. on_press(id) is called
        on each press, from any thread. Returns id -> None if held, else why not."""
        ...

    def release(self) -> None:
        """Let go of every chord (on exit: the keys must work again without us)."""
        ...


class Launcher(Protocol):
    """Starts programs: an installed entry (InstalledApp.id) or a command line."""

    def launch(self, spec: LaunchSpec) -> Any:
        """Start it and return at once; raises if it could not be started. Returns the started
        process (a handle with wait(timeout) and poll()) when it can be waited for, else None
        (an installed entry the desktop starts, a program run as administrator...)."""
        ...

    # Optional, where programs run as administrator only if registered (platform/common/admin.py):
    # register(name, spec, keep) -> bool: before `name` is saved with `spec`, registers it if it is
    # new or changed (the OS asks for the password; raises if refused); `keep`: every profile's other
    # programs to run as administrator.


class AdminHelper(Protocol):
    """A process of the platform with administrator rights, asked for once (the OS's
    prompt) when CyanManager starts, that starts the programs marked "as administrator"
    and does whatever else of the platform needs those rights (on Windows: moving
    windows, input), without asking again."""

    def start(self) -> None:
        """Start it; raises if it did not start (the prompt refused...)."""
        ...

    def stop(self) -> None: ...


class Autostart(Protocol):
    """Whether CyanManager starts (in the tray) when the user logs in, as this OS does it."""

    def enabled(self) -> bool: ...

    def set(self, on: bool) -> None: ...


class AppCatalog(Protocol):
    """The applications installed on this machine, that can be started by entry."""

    def list_installed(self) -> Sequence[InstalledApp]: ...


class IconProvider(Protocol):
    """A program's icon, as the OS shows it."""

    def icon(self, app_id: str = "", exe: str = "", size: int = 48) -> tuple[bytes, str] | None:
        """(image bytes, MIME type), or None if there is none."""
        ...


class AudioOutputs(Protocol):
    """The PC's audio outputs (core/devices.py)."""

    def outputs(self) -> list[dict]:
        """The outputs there are now: [{"id", "name", "default"}], name short and human."""
        ...

    def set_output(self, output_id: str) -> None:
        """Make this output (an id from outputs()) the default one."""
        ...


@dataclass(frozen=True)
class Platform:
    key: str                  # the profile's key for this OS: selects AppDefinition.match/launch
    name: str                 # which backend
    desktop: DesktopBackend
    processes: ProcessBackend
    catalog: AppCatalog
    config_dir: Path
    rules: ProgramRules
    hotkeys: HotkeyBackend | None = None    # global key chords, for core/hotkeys.py
    # each service's OS part, by the service's name ({"Volume": <its backend>}): the
    # service defines what it needs (cyanmanager/services/<name>), the platform provides it
    backends: Mapping[str, Any] = field(default_factory=dict)
    icons: IconProvider | None = None
    audio: AudioOutputs | None = None       # the audio outputs, for core/devices.py
    launcher: Launcher | None = None
    admin: AdminHelper | None = None        # started with the services, stopped with them
    autostart: Autostart | None = None
    # pip-installs a requirements.txt: (did it go well, its output) (core/deps.py)
    # (requirements, on_output=None): on_output is given each line as it is said
    install_packages: Callable[..., tuple[bool, str]] | None = None
    # a service's own setup for what pip cannot bring (programs, drivers): the platform's script
    # for it, by the name of the service's package (lights, clef), None if it has none; and how it
    # is run (as install_packages)
    install_script: Callable[[str], Path | None] | None = None
    run_script: Callable[..., tuple[bool, str]] | None = None     # (script, env, on_output=None)
