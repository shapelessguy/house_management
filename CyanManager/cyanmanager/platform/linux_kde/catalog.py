"""Installed applications: the XDG desktop entries (*.desktop), as the menu lists them.

An entry's id is its path under an applications/ folder with / turned into -
(kde/org.kde.foo.desktop -> kde-org.kde.foo), the same name KWin gives a
window's desktopFileName. The first folder in XDG order wins.
"""
from __future__ import annotations

import configparser
import os
from pathlib import Path

from cyanmanager.core.models import InstalledApp


def data_dirs() -> list[Path]:
    home = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    rest = os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share"
    dirs = [Path(home)] + [Path(p) for p in rest.split(":") if p]
    # Flatpak apps, in case XDG_DATA_DIRS does not have them (a service started early)
    dirs += [Path(os.path.expanduser("~/.local/share/flatpak/exports/share")), Path("/var/lib/flatpak/exports/share")]
    seen, out = set(), []
    for d in dirs:
        if d not in seen:
            seen.add(d)
            out.append(d)
    return out


def read_entry(path: Path) -> dict[str, str] | None:
    parser = configparser.RawConfigParser(interpolation=None, strict=False)
    parser.optionxform = str  # keys are case-sensitive
    try:
        parser.read(path, encoding="utf-8")
    except (configparser.Error, UnicodeDecodeError, OSError):
        return None
    if not parser.has_section("Desktop Entry"):
        return None
    return dict(parser.items("Desktop Entry"))


class DesktopEntryCatalog:
    def list_installed(self) -> list[InstalledApp]:
        found: dict[str, InstalledApp | None] = {}
        for base in data_dirs():
            apps_dir = base / "applications"
            if not apps_dir.is_dir():
                continue
            for path in sorted(apps_dir.rglob("*.desktop")):
                entry_id = str(path.relative_to(apps_dir))[: -len(".desktop")].replace(os.sep, "-")
                if entry_id in found:
                    continue  # an earlier folder overrides it, hidden or not
                e = read_entry(path)
                if (not e or e.get("Type") != "Application" or e.get("Hidden") == "true"
                        or e.get("NoDisplay") == "true" or not e.get("Name")):
                    found[entry_id] = None
                    continue
                found[entry_id] = InstalledApp(id=entry_id, name=e["Name"], command=e.get("Exec", ""),
                                               icon=e.get("Icon", ""))
        return [a for a in found.values() if a is not None]
