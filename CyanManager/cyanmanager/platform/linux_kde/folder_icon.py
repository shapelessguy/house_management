"""Folder Icon on KDE: Dolphin's right-click entry is a service menu
(~/.local/share/kio/servicemenus/, executable, as KIO wants it), and this module is the program it
runs: python -m cyanmanager.platform.linux_kde.folder_icon_window FOLDER.

What the window needs from Linux: Windows attributes on NTFS through ntfs-3g's
system.ntfs_attrib_be, the mount a folder is on (/proc/self/mountinfo), and KDE's
PreviewSettings/EnableRemoteFolderThumbnail, without which KIO ignores .directory on a network
mount (kfileitem.cpp)."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from cyanmanager.paths import PROJECT_ROOT

from ..common.folder_icon import APP_ICON_SVG
from .autostart import _quoted

NTFS_ATTR = "system.ntfs_attrib_be"
NETWORK_FS = {"cifs", "smb3", "smbfs", "nfs", "nfs4", "ceph", "glusterfs", "9p", "afs", "davfs",
              "fuse.sshfs", "fuse.rclone", "fuse.kio-fuse", "fuse.davfs2", "fuse.smbnetfs"}
MODULE = "cyanmanager.platform.linux_kde.folder_icon_window"


class KdeFolderIconMenu:
    def __init__(self, path: Path | None = None, python: str | None = None):
        data = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
        self.path = path or data / "kio" / "servicemenus" / "cyanmanager-folder-icon.desktop"
        self.python = python or sys.executable

    def entry(self) -> str:
        command = [self.python, "-m", MODULE]
        return "\n".join([
            "[Desktop Entry]",
            "Type=Service",
            "MimeType=inode/directory;",
            "X-KDE-RequiredNumberOfUrls=1",
            "Actions=folderIcon;",
            "",
            "[Desktop Action folderIcon]",
            "Name=Folder icon…",
            f"Icon={APP_ICON_SVG}",
            "Exec=" + " ".join(_quoted(a) for a in command) + " %f",
            f"Path={PROJECT_ROOT}",
            "",
        ])

    def installed(self) -> bool:
        return self.path.is_file()

    def install(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(self.entry(), encoding="utf-8")
        self.path.chmod(0o755)           # KIO shows a service menu only if it is executable

    def remove(self) -> None:
        self.path.unlink(missing_ok=True)


class KdeFolderOps:
    def set_attributes(self, path: Path, add: int = 0, remove: int = 0) -> None:
        try:
            attrs = int.from_bytes(os.getxattr(path, NTFS_ATTR), "big")
        except OSError:
            return                       # not NTFS through ntfs-3g: there are none
        new = (attrs | add) & ~remove
        if new != attrs:
            try:
                os.setxattr(path, NTFS_ATTR, new.to_bytes(4, "big"))
            except OSError:
                pass

    def is_network(self, path: Path) -> bool:
        return mount_fstype(path) in NETWORK_FS

    def allow_network_icons(self) -> bool:
        key = ["--file", "kdeglobals", "--group", "PreviewSettings", "--key", "EnableRemoteFolderThumbnail"]
        now = subprocess.run(["kreadconfig6", *key, "--default", "false"],
                             capture_output=True, text=True).stdout.strip().lower()
        if now == "true":
            return False
        subprocess.run(["kwriteconfig6", *key, "--type", "bool", "true"], check=True)
        return True

    def changed(self, folder: Path) -> None:
        try:
            os.utime(folder)             # Dolphin's directory watch notices
        except OSError:
            pass


def mount_fstype(path: Path) -> str:
    """The type of the mount `path` is on; the last one mounted there wins (cifs over autofs)."""
    target, best, fstype = os.path.realpath(path), "", ""
    try:
        with open("/proc/self/mountinfo", encoding="utf-8") as f:
            for line in f:
                left, _, right = line.partition(" - ")
                mnt = left.split()[4].replace("\\040", " ")
                if (target == mnt or target.startswith(mnt.rstrip("/") + "/")) and len(mnt) >= len(best):
                    best, fstype = mnt, right.split()[0]
    except OSError:
        pass
    return fstype

