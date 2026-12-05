"""Profiles: JSON files in <config_dir>/configurations, the current one named in
<config_dir>/profile.txt (the layout of the old CyanManager: its profiles can be
copied in as they are, the platform's `upgrade_profile` converting them when read).

A profile holds the applications with their placement, which services run, and each
service's own part (section / put_section: "hotkeys"...).
Top-level keys this version does not know are kept and written back, so an
older CyanManager never drops what a newer one saved.
"""
from __future__ import annotations

import json
import os
import re
import threading
from pathlib import Path
from typing import Any, Callable

from .models import AppDefinition

DEFAULT_PROFILE = "default"
_NAME = re.compile(r"^[\w .-]{1,64}$")


class ProfileError(Exception):
    pass


def _atomic_write(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


class ProfileStore:
    def __init__(self, config_dir: Path, upgrade: Callable[[dict], dict] | None = None):
        """upgrade: a profile file as read -> as this version keeps it (older formats)."""
        self.config_dir = Path(config_dir)
        self._upgrade = upgrade
        self.profiles_dir = self.config_dir / "configurations"
        self.current_file = self.config_dir / "profile.txt"
        self._lock = threading.RLock()
        self.profiles_dir.mkdir(parents=True, exist_ok=True)
        self.version = 0  # moves on every change: pollers can tell something changed
        self._listeners: list[Callable[[], None]] = []
        self._profile = self._read_current()
        self._data = self._load(self._profile)

    # ------------------------------------------------------------ profiles

    def _path(self, profile: str) -> Path:
        if not _NAME.match(profile):
            raise ProfileError(f"invalid profile name: {profile!r}")
        return self.profiles_dir / f"{profile}.json"

    def _read_current(self) -> str:
        if self.current_file.exists():
            name = self.current_file.read_text(encoding="utf-8").strip()
            if name and self._path(name).exists():
                return name
        return DEFAULT_PROFILE

    def _load(self, profile: str) -> dict[str, Any]:
        path = self._path(profile)
        if not path.exists():
            return {"applications": {}}
        data = json.loads(path.read_text(encoding="utf-8"))
        if self._upgrade is not None:
            data = self._upgrade(data)
        data.setdefault("applications", {})
        return data

    def _save(self) -> None:
        _atomic_write(self._path(self._profile), json.dumps(self._data, indent=2, ensure_ascii=False) + "\n")
        self._changed()

    def _changed(self) -> None:
        self.version += 1
        for fn in list(self._listeners):
            fn()

    def subscribe(self, fn: Callable[[], None]) -> None:
        """fn() after every change (under the store's lock: it must only take note)."""
        self._listeners.append(fn)

    def unsubscribe(self, fn: Callable[[], None]) -> None:
        if fn in self._listeners:
            self._listeners.remove(fn)

    @property
    def profile(self) -> str:
        return self._profile

    def list_profiles(self) -> list[str]:
        names = {p.stem for p in self.profiles_dir.glob("*.json")}
        names.add(self._profile)
        return sorted(names)

    def switch(self, profile: str) -> None:
        with self._lock:
            self._data = self._load(profile)
            self._profile = profile
            if not self._path(profile).exists():  # a new profile: it exists from now on
                self._save()
            _atomic_write(self.current_file, profile + "\n")
            self._changed()

    # ------------------------------------------------------------ applications

    def put_apps(self, apps: list[AppDefinition]) -> None:
        """Replace several applications in one save."""
        with self._lock:
            for app in apps:
                self._data["applications"][app.name] = app.to_dict()
            self._save()

    def list_apps(self) -> list[AppDefinition]:
        with self._lock:
            return [AppDefinition.from_dict(n, d) for n, d in sorted(self._data["applications"].items(),
                                                                       key=lambda kv: kv[0].casefold())]

    def get_app(self, name: str) -> AppDefinition | None:
        with self._lock:
            d = self._data["applications"].get(name)
            return AppDefinition.from_dict(name, d) if d is not None else None

    def put_app(self, app: AppDefinition, old_name: str | None = None) -> None:
        """Add or replace an application; with old_name, rename that one to app.name."""
        name = app.name.strip()
        if not name:
            raise ProfileError("an application needs a name")
        with self._lock:
            apps = self._data["applications"]
            if old_name is not None and old_name != name:
                if old_name not in apps:
                    raise ProfileError(f"no application named {old_name!r}")
                if name in apps:
                    raise ProfileError(f"an application named {name!r} already exists")
                del apps[old_name]
            apps[name] = app.to_dict()
            self._save()

    def delete_app(self, name: str) -> bool:
        with self._lock:
            if self._data["applications"].pop(name, None) is None:
                return False
            self._save()
            return True

    # ------------------------------------------------------------ a service's own part

    def section(self, key: str, default: Any = None) -> Any:
        """A top-level part of the profile, as saved (a service keeps its settings in one:
        "hotkeys"...). A copy: change it with put_section."""
        with self._lock:
            return json.loads(json.dumps(self._data.get(key, default)))

    def put_section(self, key: str, value: Any) -> None:
        with self._lock:
            self._data[key] = value
            self._save()

    # ------------------------------------------------------------ services

    def get_services(self) -> dict[str, dict]:
        """name -> {"enabled": bool, ...}: what the profile says of each service."""
        with self._lock:
            svc = self._data.get("services")
            return {n: dict(c) for n, c in svc.items() if isinstance(c, dict)} if isinstance(svc, dict) else {}

    def set_service(self, name: str, **changes) -> None:
        with self._lock:
            svc = self._data.setdefault("services", {})
            if not isinstance(svc, dict):
                svc = self._data["services"] = {}
            svc[name] = {**svc.get(name, {}), **changes}
            self._save()
