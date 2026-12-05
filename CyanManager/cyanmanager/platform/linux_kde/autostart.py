"""Started at login, as the freedesktop autostart says: a desktop entry in
~/.config/autostart, which Plasma runs when the user's session starts."""
from __future__ import annotations

import os
import sys
from pathlib import Path

from cyanmanager.paths import PROJECT_ROOT


def _quoted(arg: str) -> str:
    """An Exec argument, quoted as the desktop entry spec says."""
    if not any(c in arg for c in ' \t"\'\\`$;&|<>()*?#~'):
        return arg
    return '"' + "".join("\\" + c if c in '"`$\\' else c for c in arg) + '"'


class XdgAutostart:
    def __init__(self, path: Path | None = None):
        config = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
        self.path = path or config / "autostart" / "cyanmanager.desktop"

    def enabled(self) -> bool:
        return self.path.is_file()

    def entry(self) -> str:
        command = [sys.executable, "-m", "cyanmanager", "tray"]
        icon = Path(__file__).resolve().parents[2] / "api" / "static" / "icon-256.png"
        return "\n".join([
            "[Desktop Entry]",
            "Type=Application",
            "Name=CyanManager",
            "Comment=Windows, services and hotkeys: started at login, in the tray",
            "Exec=" + " ".join(_quoted(a) for a in command),
            f"Path={PROJECT_ROOT}",
            f"Icon={icon}",
            "Terminal=false",
            "X-GNOME-Autostart-enabled=true",
            "",
        ])

    def set(self, on: bool) -> None:
        if not on:
            self.path.unlink(missing_ok=True)
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(self.entry(), encoding="utf-8")
