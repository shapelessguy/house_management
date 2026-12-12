"""The Folder Icon window (services/folder_icon), the same on Linux and Windows: a program of its
own, opened by the file manager's "Folder icon…" on a folder (python -m
cyanmanager.platform.<os>.folder_icon_window FOLDER, which hands run() that OS's FolderOps).

For a folder it keeps three files:
  .dir_info.ico  the icon (16-256 px, square, transparent padding)
  .directory     KDE / Dolphin:  [Desktop Entry] Icon=./.dir_info.ico
  desktop.ini    Windows:        [.ShellClassInfo] IconResource=.dir_info.ico,0
and which of the two point at it is the window's slider: Linux only, both, Windows only.

files.py is the files; app.py the window; picker.py the internet picker (Iconify, Openverse,
a link). What differs per OS is FolderOps.
"""
from __future__ import annotations

from pathlib import Path
from typing import Protocol

# Windows file attributes (FILE_ATTRIBUTE_*), also what ntfs-3g shows on Linux
READONLY, HIDDEN, SYSTEM = 0x1, 0x2, 0x4

# Folder Icon's own icon: the menu entries' and the window's. icon.ico is made from icon.svg
# (every size, by files.ico_bytes) for Explorer, which reads no SVG; remake it when the SVG changes.
APP_ICON_SVG = Path(__file__).resolve().parent / "icon.svg"
APP_ICON_ICO = APP_ICON_SVG.with_suffix(".ico")


class FolderOps(Protocol):
    def set_attributes(self, path: Path, add: int = 0, remove: int = 0) -> None:
        """Windows attributes, where the filesystem has them (NTFS); nothing elsewhere."""
        ...

    def is_network(self, path: Path) -> bool:
        """On a network drive (the file manager may not read .directory there)."""
        ...

    def allow_network_icons(self) -> bool:
        """Make the file manager read folder icons on network drives; True if it just changed."""
        ...

    def changed(self, folder: Path) -> None:
        """Tell the file manager the folder's icon changed."""
        ...


def run(ops: FolderOps, argv: list[str]) -> int:
    from .app import main
    return main(ops, argv)


def os_ops() -> FolderOps:
    """This OS's FolderOps."""
    import sys
    if sys.platform == "win32":
        from cyanmanager.platform.windows.folder_icon import WindowsFolderOps
        return WindowsFolderOps()
    from cyanmanager.platform.linux_kde.folder_icon import KdeFolderOps
    return KdeFolderOps()


def apply_icon(folder: Path, image: Path, target: str | None = None, ops: FolderOps | None = None) -> str:
    """The window's "Choose from system", without the window: `image` (any picture Qt reads,
    a multi-size .ico's largest frame) becomes `folder`'s icon, for `target` ("linux", "both",
    "windows"; None: what the window's slider was last set to). Returns the target used.
    Needs no QApplication: only QImage, which works off the GUI thread too."""
    from . import files as F
    target = target or F.default_target()
    if target not in F.TARGETS:
        raise ValueError(f"target must be one of {F.TARGETS}, not {target!r}")
    F.set_icon(Path(folder), Path(image), target, ops or os_ops())
    return target
