"""The core's entry point: what the API, the tray and the CLI call."""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import Any

from .models import (AppDefinition, FunctionDefinition, AppPlacement, Display, InstalledApp, LaunchSpec, Rect, ScanResult, WindowInfo,
                     WindowState)
from .password import Password
from .devices import Devices
from .hotkeys import Hotkeys
from .services import ServiceManager
from .displays import display_order
from .layout import capture, desktops_needed, layout_key, plan
from .linking import link_installed
from .placement import place
from .ports import Platform
from .scanner import scan as scan_apps, suggest_app, take_snapshot
from .store import ProfileError, ProfileStore

log = logging.getLogger(__name__)

ACTIVE = object()       # the layout of the monitor profile in use (else the default one)
LAYOUTS = "layouts"     # the profile's section: {<os>: [<monitor profile>, ...]}, those with a layout of their own


class CyanManager:
    CATALOG_TTL = 60.0  # seconds: installed apps change rarely

    def __init__(self, platform: Platform, store: ProfileStore | None = None):
        self.platform = platform
        self.store = store or ProfileStore(platform.config_dir)
        self._catalog: list[InstalledApp] = []
        self._catalog_at = 0.0
        self._catalog_lock = threading.Lock()
        self._icons: dict[tuple[str, str, int], tuple[bytes, str] | None] = {}
        self.password = Password()             # handed over by another program, for TYPE_PASSWORD
        self.devices = Devices(self)
        self.hotkeys = Hotkeys(self, platform.hotkeys)
        self.services = ServiceManager(self)   # filled by cyanmanager.services.install (build.py)

    # ------------------------------------------------------------ scanning

    def displays(self) -> list[Display]:
        return list(take_snapshot(self.platform).displays)

    def set_primary(self, names: list[str] | str) -> list[Display]:
        """Screens by priority (id, connector or name, whole or in part): the first of them
        connected becomes primary, the rest follow in this order. Returns the screens."""
        if isinstance(names, str):
            names = [n for n in names.split(",")]
        names = [n.strip() for n in names if n.strip()]
        found = display_order(names, self.displays())
        if not found:
            raise ProfileError(f"none of these screens is connected: {', '.join(names)}")
        self.platform.desktop.set_display_order([d.connector for d in found])
        return self.displays()

    def scan(self) -> ScanResult:
        return scan_apps(self.platform, self.store.list_apps(), installed=self.installed_apps())

    def installed_apps(self, refresh: bool = False) -> list[InstalledApp]:
        with self._catalog_lock:
            if refresh or time.monotonic() - self._catalog_at > self.CATALOG_TTL:
                self._catalog = sorted(self.platform.catalog.list_installed(), key=lambda a: a.name.casefold())
                self._catalog_at = time.monotonic()
            return list(self._catalog)

    def _installed_for(self, app_id: str) -> InstalledApp | None:
        if not app_id:
            return None
        key = app_id.casefold()
        for a in self.installed_apps():
            if a.id.casefold() == key:
                return a
        return None

    def icon(self, app_id: str = "", exe: str = "", size: int = 48) -> tuple[bytes, str] | None:
        """A program's icon (bytes, MIME type), by its app id and/or its file; remembered."""
        if self.platform.icons is None or not (app_id or exe):
            return None
        key = (app_id, exe, size)
        if key not in self._icons:
            hit = self.platform.icons.icon(app_id=app_id, exe=exe, size=size)
            if hit is None:
                return None          # not kept: the program may be installed in a moment
            self._icons[key] = hit
        return self._icons[key]

    # ------------------------------------------------------------ windows

    def move_window(self, window_id: str, display_id: str, mode: str = "keep") -> dict:
        """Send a window to a display: kept in proportion, maximized, a half, or centred."""
        snap = take_snapshot(self.platform)
        win = next((w for w in snap.windows if w.id == window_id), None)
        if win is None:
            raise ProfileError(f"no open window {window_id!r}")
        displays = {d.id: d for d in snap.displays}
        if display_id not in displays:
            raise ProfileError(f"no display {display_id!r}")
        p = place(win.rect, displays.get(win.display_id), displays[display_id], mode)
        self.platform.desktop.set_window(window_id, p.rect, p.state, activate=True)
        return {"rect": p.rect.to_dict() if p.rect else None, "state": str(p.state)}

    def set_window(self, window_id: str, rect: Rect | None = None, state: WindowState | None = None,
                   activate: bool = True, on_top: bool | None = None) -> None:
        self.platform.desktop.set_window(window_id, rect, state, activate=activate, on_top=on_top)

    def close_window(self, window_id: str) -> None:
        """Close a window as its close button does (the program may ask to save first)."""
        if not any(w.id == window_id for w in take_snapshot(self.platform).windows):
            raise ProfileError(f"no open window {window_id!r}")
        self.platform.desktop.close_window(window_id)

    # ------------------------------------------------------------ virtual desktops

    def _desktop(self, snap, number: int):
        d = next((d for d in snap.desktops if d.number == number), None)
        if d is None:
            raise ProfileError(f"there is no desktop {number} (there are {len(snap.desktops)})")
        return d

    def send_to_desktop(self, window_id: str, numbers: list[int] | int | None) -> None:
        """Put a window on these virtual desktops (Ctrl+F<number>); empty or None: on all of them."""
        snap = take_snapshot(self.platform)
        if not any(w.id == window_id for w in snap.windows):
            raise ProfileError(f"no open window {window_id!r}")
        if isinstance(numbers, int):
            numbers = [numbers]
        ids = [self._desktop(snap, n).id for n in sorted(set(numbers or []))]
        self.platform.desktop.set_window(window_id, None, None, desktop_ids=ids)

    def switch_desktop(self, number: int) -> None:
        self.platform.desktop.switch_desktop(self._desktop(take_snapshot(self.platform), number).id)

    def create_desktop(self) -> int:
        n = len(take_snapshot(self.platform).desktops) + 1
        self.platform.desktop.create_desktop(f"Desktop {n}")
        return n

    # ------------------------------------------------------------ saved layouts

    def layouts(self) -> list[str]:
        """The monitor profiles with a layout of their own on this OS (the others use the default)."""
        saved = self.store.section(LAYOUTS, None)
        names = saved.get(self.platform.key) if isinstance(saved, dict) else None
        return [str(n) for n in names] if isinstance(names, list) else []

    def _put_layouts(self, names: list[str]) -> None:
        saved = self.store.section(LAYOUTS, None)
        saved = dict(saved) if isinstance(saved, dict) else {}
        saved[self.platform.key] = names
        self.store.put_section(LAYOUTS, {k: v for k, v in sorted(saved.items()) if v})

    def _layout_name(self, layout: str | None) -> str | None:
        """A layout's name as kept (None, "" or "default": the default one); raises if there is none."""
        if not layout or layout.casefold() == "default":
            return None
        hit = next((n for n in self.layouts() if n.casefold() == layout.casefold()), None)
        if hit is None:
            raise ProfileError(f"no layout for the monitor profile {layout!r}")
        return hit

    @property
    def monitor_profile(self) -> str | None:
        """The monitor profile last applied on this PC."""
        return self._local().get("monitor_profile") or None

    def active_layout(self) -> str | None:
        """The layout in use: the monitor profile's own, if it has one; None: the default."""
        mp = self.monitor_profile
        return next((n for n in self.layouts() if mp and n.casefold() == mp.casefold()), None)

    def _key(self, layout: Any = ACTIVE) -> str:
        return layout_key(self.platform.key, self.active_layout() if layout is ACTIVE else self._layout_name(layout))

    def create_layout(self, profile: str) -> str:
        """A layout of its own for a monitor profile, a copy of the default one to start from."""
        mp = self.devices.monitor_profile(profile)
        if mp is None:
            raise ProfileError(f"no monitor profile {profile!r}")
        name, names = mp["name"], self.layouts()
        if any(n.casefold() == name.casefold() for n in names):
            raise ProfileError(f"{name} already has a layout")
        key, apps = layout_key(self.platform.key, name), self.store.list_apps()
        for app in apps:
            app.set_placement(key, app.placement_on(self.platform.key))
        self.store.put_apps(apps)
        self._put_layouts(names + [name])
        return name

    def delete_layout(self, profile: str) -> None:
        """The monitor profile's layout gone: it uses the default one again."""
        name = self._layout_name(profile)
        if name is None:
            raise ProfileError("the default layout cannot be deleted")
        key, apps = layout_key(self.platform.key, name), self.store.list_apps()
        changed = [a for a in apps if key in a.placements]
        for app in changed:
            app.set_placement(key, None)
        if changed:
            self.store.put_apps(changed)
        self._put_layouts([n for n in self.layouts() if n != name])

    def monitor_profile_applied(self, name: str, settle: float = 3.0) -> None:
        """Remembered as the one in use; its layout (or the default) applied once the screens settle."""
        self._set_local(monitor_profile=name)

        def later():
            time.sleep(settle)
            try:
                log.info("monitor profile %s: layout %s: %s", name, self.active_layout() or "default", self.apply_layout())
            except Exception:
                log.exception("monitor profile %s: applying its layout", name)
        threading.Thread(target=later, name=f"layout for {name}", daemon=True).start()

    def set_placement(self, name: str, placement: AppPlacement | None, layout: Any = None) -> AppDefinition:
        app = self.store.get_app(name)
        if app is None:
            raise ProfileError(f"no application named {name!r}")
        app.set_placement(self._key(layout), placement)     # this OS's: each OS has its own
        self.store.put_app(app)
        return app

    # ------------------------------------------------------------ applications' own icons

    @property
    def icons_dir(self) -> Path:
        """Where applications' own icons are (PNGs, gitignored): next to the profiles."""
        return self.store.profiles_dir / "icons"

    def set_icon(self, name: str, icon: str) -> AppDefinition:
        """The application's own icon (a file name in icons_dir; "": none). The old file goes
        when no application of any profile uses it any more."""
        app = self.store.get_app(name)
        if app is None:
            raise ProfileError(f"no application named {name!r}")
        old, app.icon = app.icon, icon
        self.store.put_app(app)
        if old and old != icon and not any(a.icon == old for _, a in self.store.apps_in_every_profile()):
            (self.icons_dir / old).unlink(missing_ok=True)
        return app

    def icon_file(self, icon: str) -> Path | None:
        """An application's own icon file, by its name; None if it is not there."""
        p = self.icons_dir / Path(icon).name
        return p if icon and p.name == icon and p.is_file() else None

    def capture_layout(self, names: list[str] | None = None, layout: Any = ACTIVE) -> list[str]:
        """Save where the running applications' windows are now (all, or those named)."""
        key = self._key(layout)
        snap = take_snapshot(self.platform)
        apps = self.store.list_apps()
        statuses = {s.name: s for s in scan_apps(self.platform, apps, snap, installed=self.installed_apps()).apps}
        saved = []
        for app in apps:
            if names is not None and app.name not in names:
                continue
            wins = statuses[app.name].windows
            p = capture(wins[0], snap, app.placement_on(key)) if wins else None
            if p is not None:
                app.set_placement(key, p)
                saved.append(app)
        if saved:
            self.store.put_apps(saved)
        return [a.name for a in saved]

    def apply_layout(self, names: list[str] | None = None, windows: set[str] | None = None,
                     layout: Any = ACTIVE) -> dict:
        """Put the placed applications' windows where the layout says (the one in use, or
        that named: None the default), creating the virtual desktops it needs first.
        `windows`: only these (by id), the others left where they are."""
        key = self._key(layout)
        apps = [a for a in self.store.list_apps() if names is None or a.name in names]
        created = []
        need = desktops_needed(apps, key)
        snap = take_snapshot(self.platform)
        while len(snap.desktops) < need:
            created.append(self.create_desktop())
            snap = take_snapshot(self.platform)
        statuses = scan_apps(self.platform, self.store.list_apps(), snap, installed=self.installed_apps()).apps
        moves, skipped = plan(apps, list(statuses), list(snap.displays), key)
        if windows is not None:
            moves = [m for m in moves if m.window_id in windows]
        by_number = {d.number: d.id for d in snap.desktops}
        moved, closed, failed = [], [], []
        for m in moves:
            if m.state == WindowState.CLOSED:
                try:
                    self.platform.desktop.close_window(m.window_id)
                    closed.append(m.app)
                except Exception as e:
                    failed.append(f"{m.app}: {e}")
                continue
            ids = [by_number[n] for n in m.desktops]
            try:
                self.platform.desktop.set_window(m.window_id, m.rect, WindowState(m.state), desktop_ids=ids,
                                                 on_top=m.on_top)
                moved.append(m.app + (" (primary screen: its screen is not connected)" if m.fallback else ""))
            except Exception as e:
                failed.append(f"{m.app}: {e}")
        return {"moved": moved, "closed": sorted(set(closed)), "skipped": [f"{n}: {r}" for n, r in skipped], "failed": failed,
                "created_desktops": created}

    # ------------------------------------------------------------ applications

    def link_installed_apps(self) -> list[str]:
        """Applications with nothing for this OS, given the installed app of the same name."""
        apps = self.store.list_apps()
        linked = [a for a in apps if link_installed(a, self.platform.key, self.installed_apps())]
        if linked:
            self.store.put_apps(linked)
        return [a.name for a in linked]

    # ------------------------------------------------------------ start / stop

    def _app(self, name: str) -> AppDefinition:
        app = self.store.get_app(name)
        if app is None:
            raise ProfileError(f"no application named {name!r}")
        return app

    def _sync_admin(self, name: str, spec: LaunchSpec | None, old_name: str | None = None,
                    kind: str = "app") -> None:
        """The platform's registry of programs to run as administrator, in line with `name`
        (an application, or a function: kind "function") about to be saved with `spec`
        (None: removed): the OS asks for the password if it changes; raises if refused."""
        key = self.platform.key
        register = getattr(self.platform.launcher, "register", None)
        if register is None:
            return
        this = lambda p, k, n: p == self.store.profile and k == kind and n in (name, old_name)
        keep = [a.launcher(key) for p, a in self.store.apps_in_every_profile()
                if a.launcher(key).elevated and not this(p, "app", a.name)]
        keep += [f.launcher(key) for p, f in self.store.functions_in_every_profile()
                 if f.launcher(key).elevated and not this(p, "function", f.name)]
        register(name, spec, keep)

    def save_app(self, app: AppDefinition, old_name: str | None = None) -> None:
        """store.put_app, but a program to run as administrator that is new or changed is
        registered first, and one no longer used unregistered (the OS asks for the
        password): refused, nothing is saved."""
        self._sync_admin(app.name, app.launcher(self.platform.key), old_name)
        self.store.put_app(app, old_name=old_name)

    def delete_app(self, name: str) -> bool:
        """store.delete_app, its program to run as administrator unregistered first (the
        password): refused, nothing is removed."""
        if self.store.get_app(name) is None:
            return False
        self._sync_admin(name, None)
        icon = self.store.get_app(name).icon
        found = self.store.delete_app(name)
        if icon and not any(a.icon == icon for _, a in self.store.apps_in_every_profile()):
            (self.icons_dir / icon).unlink(missing_ok=True)
        return found

    def save_function(self, fn: FunctionDefinition, old_name: str | None = None) -> None:
        """store.put_function, its command registered first if it runs as administrator (the
        OS asks for the password): refused, nothing is saved."""
        self._sync_admin(fn.name, fn.launcher(self.platform.key), old_name, kind="function")
        self.store.put_function(fn, old_name=old_name)

    def delete_function(self, name: str) -> bool:
        if self.store.get_function(name) is None:
            return False
        self._sync_admin(name, None, kind="function")
        return self.store.delete_function(name)

    def run_function(self, name: str) -> LaunchSpec:
        """Run a function's command for this OS. Returns what was run."""
        return self.start_function(name)[0]

    def start_function(self, name: str) -> tuple[LaunchSpec, Any]:
        """run_function, and the process it started when it can be waited for (else None)."""
        fn = self.store.get_function(name)
        if fn is None:
            raise ProfileError(f"no function named {name!r}")
        spec = fn.launcher(self.platform.key)
        if spec.empty:
            raise ProfileError(f"{name}: no command for {self.platform.key}")
        if self.platform.launcher is None:
            raise ProfileError("this platform cannot start programs yet")
        return spec, self.platform.launcher.launch(spec)

    def start_app(self, name: str) -> LaunchSpec:
        """Start an application as its Start settings for this OS say; without them, by the
        installed entry its app id names. Returns what was started."""
        app, key = self._app(name), self.platform.key
        st = next((a for a in self.scan().apps if a.name == name), None)
        if st is not None and st.running:   # a second copy is never what is wanted
            raise ProfileError(f"{name} is already running" + ("" if st.windows else " (without a window: in the tray?)"))
        spec = app.launcher(key)
        if spec.empty:
            installed = self._installed_for(app.matcher(key).app_id)
            if installed is None:
                raise ProfileError(f"{name}: nothing to start it with on {key} (set its Start fields)")
            spec = LaunchSpec(entry=installed.id)
        if self.platform.launcher is None:
            raise ProfileError("this platform cannot start programs yet")
        self.platform.launcher.launch(spec)
        p = app.placement_on(self._key())
        if p is not None and p.enabled:
            threading.Thread(target=self._place_when_shown, args=(name,), name=f"place {name}", daemon=True).start()
        return spec

    # ------------------------------------------------------------ the admin helper

    @property
    def _local_file(self) -> Path:
        """This PC's own settings (not a profile's: profiles are shared between PCs)."""
        return Path(self.platform.config_dir) / "local.json"

    def _local(self) -> dict[str, Any]:
        try:
            data = json.loads(self._local_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def _set_local(self, **values: Any) -> None:
        data = {**self._local(), **values}
        tmp = self._local_file.with_name(self._local_file.name + ".tmp")
        tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, self._local_file)

    @property
    def admin_at_start(self) -> bool:
        """Whether the admin helper starts with CyanManager (on this PC; at first, yes)."""
        return bool(self._local().get("admin_at_start", True))

    def admin_state(self) -> dict[str, Any] | None:
        """None where the platform has no helper; else whether it runs, whether it starts
        with CyanManager, and why it is not running."""
        helper = self.platform.admin
        if helper is None:
            return None
        running = bool(getattr(helper, "running", False))
        return {"running": running, "at_start": self.admin_at_start,
                "error": "" if running else getattr(helper, "error", "")}

    def start_admin(self, at_start: bool = False) -> None:
        """The platform's admin helper (the OS's one prompt). Raises if it did not start.
        at_start: as CyanManager starts: only if this PC wants it."""
        helper = self.platform.admin
        if helper is None or getattr(helper, "running", False):
            return
        if at_start and not self.admin_at_start:
            log.info("admin helper not started: CyanManager runs without administrator rights (this PC's choice)")
            return
        helper.start()

    def stop_admin(self) -> None:
        if self.platform.admin is not None:
            self.platform.admin.stop()

    def set_admin(self, on: bool) -> None:
        """Run with administrator rights or not, now and at the next starts. On: the OS
        asks; refused, nothing changes (raises). Off: the helper stops."""
        if self.platform.admin is None:
            raise ProfileError("this platform has no administrator mode")
        if on:
            self.start_admin()
        else:
            self.stop_admin()
        self._set_local(admin_at_start=on)

    place_timeout = 90.0    # how long a started application's window is waited for
    place_settle = 0.8      # after it shows: programs often size their window once more
    place_follow = 30.0     # after the first: a window shown later is placed too (Steam's updater, then Steam)
    place_poll = 0.5

    def _place_when_shown(self, name: str) -> None:
        """Once the application just started shows a window, put it where the layout says;
        a window that shows within place_follow after that (the real one, after a splash or
        an updater that closes) is placed too. Only new windows: one already placed and
        moved by hand meanwhile stays where it was put."""
        end = time.monotonic() + self.place_timeout
        placed: set[str] = set()
        while time.monotonic() < end:
            time.sleep(self.place_poll)
            try:
                st = next((a for a in self.scan().apps if a.name == name), None)
            except Exception:
                continue
            if st is None:
                return                     # removed meanwhile
            ids = {w.id for w in st.windows}
            if ids - placed:
                time.sleep(self.place_settle)
                try:
                    self.apply_layout([name], windows=ids - placed)
                except Exception:
                    log.exception("placing %s after its start failed", name)
                if not placed:
                    end = time.monotonic() + self.place_follow
                placed |= ids

    stop_wait = 20.0        # how long an application's own stop command is given to take it down

    def stop_app(self, name: str, grace: float = 3.0) -> dict:
        """Close its windows (as their close button does); whatever of it still runs after
        `grace` seconds is ended, politely then by force. An application with a stop command
        (LaunchSpec.stop) has that run instead, and is waited for to be down."""
        app = self._app(name)
        st = next((a for a in self.scan().apps if a.name == name), None)
        if st is None or not st.running:
            return {"closed": 0, "terminated": [], "left": []}
        spec = app.launcher(self.platform.key)
        if spec.stop:
            return self._stop_by_command(name, spec)
        closed = 0
        for w in st.windows:
            try:
                self.platform.desktop.close_window(w.id)
                closed += 1
            except Exception:
                pass
        pids = list(st.pids)
        end = time.monotonic() + (grace if closed else 0)
        alive = self.platform.processes.alive(pids)
        while alive and time.monotonic() < end:
            time.sleep(0.2)
            alive = self.platform.processes.alive(pids)
        left = self.platform.processes.terminate(alive) if alive else []
        return {"closed": closed, "terminated": [p for p in alive if p not in left], "left": left}

    def _stop_by_command(self, name: str, spec: LaunchSpec) -> dict:
        if self.platform.launcher is None:
            raise ProfileError("this platform cannot start programs yet")
        self.platform.launcher.launch(LaunchSpec(command=list(spec.stop), cwd=spec.cwd))
        end = time.monotonic() + self.stop_wait
        while True:
            st = next((a for a in self.scan().apps if a.name == name), None)
            if st is None or not st.running:
                return {"closed": 0, "terminated": [], "left": [], "stop": list(spec.stop)}
            if time.monotonic() >= end:
                return {"closed": 0, "terminated": [], "left": list(st.pids), "stop": list(spec.stop)}
            time.sleep(self.place_poll)

    def app_from_window(self, window_id: str, name: str | None = None, save: bool = True) -> AppDefinition:
        """Make an application of an open window, placed in the layout where the window is
        (and save it to the profile)."""
        snap = take_snapshot(self.platform)
        win: WindowInfo | None = next((w for w in snap.windows if w.id == window_id), None)
        if win is None:
            raise ProfileError(f"no open window {window_id!r}")
        proc = next((p for p in snap.processes if p.pid == win.pid), None)
        taken = {a.name for a in self.store.list_apps()}
        app = suggest_app(self.platform.key, self.platform.rules, win, proc, self._installed_for(win.app_id), taken)
        if name:
            if name in taken:
                raise ProfileError(f"an application named {name!r} already exists")
            app.name = name
        app.set_placement(self.platform.key, capture(win, snap))    # in this OS's layout as it is now
        if (active := self.active_layout()) is not None:             # and in the one in use
            app.set_placement(layout_key(self.platform.key, active), capture(win, snap))
        if save:
            self.store.put_app(app)
        return app
