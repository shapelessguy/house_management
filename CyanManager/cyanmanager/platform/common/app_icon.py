"""The "Application icon" window: picks an icon for one of the profile's applications, with
the Folder Icon window's two pickers (folder_icon): an image from the computer, or one from the
internet (Iconify icons, Openverse images, a link). CyanManager's page runs it, on this PC's
screen, as a program of its own:

    python -m cyanmanager.platform.common.app_icon ICONS_DIR APP_NAME

The image is squared (transparent padding), saved as a 256 px PNG under a free name in
ICONS_DIR, and that file name printed on stdout: exit 0. Cancelled: exit 1, nothing printed.
"""
from __future__ import annotations

import re
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

SIZE = 256
# CyanManager's own icon: the window's and its dialogs' (Windows has no icon theme to ask)
APP_ICON = Path(__file__).resolve().parents[2] / "api" / "static" / "icon-256.png"
_one = threading.Lock()     # one window at a time


def pick(icons_dir: Path, app: str) -> str | None:
    """Run the window (a process of its own, with its own Qt event loop) and wait for it:
    the file name of the icon saved in icons_dir, or None if cancelled."""
    with _one:
        r = subprocess.run([sys.executable, "-m", __name__, str(icons_dir), app], capture_output=True, text=True)
    if r.returncode not in (0, 1):
        raise RuntimeError(f"the icon window failed: {(r.stderr.strip().splitlines() or ['?'])[-1]}")
    out = r.stdout.strip().splitlines()
    return out[-1] if r.returncode == 0 and out else None


from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QIcon  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QApplication, QCommandLinkButton, QDialog, QLabel, QMessageBox, QPushButton, QVBoxLayout,
)

from .folder_icon import files as F  # noqa: E402
from .folder_icon.image_dialog import choose_image  # noqa: E402


def free_name(folder: Path, app: str) -> Path:
    stem = re.sub(r"[^\w\- ]+", "_", app).strip(" ._")[:60] or "app"
    dest, n = folder / f"{stem}.png", 1
    while dest.exists():
        dest = folder / f"{stem} ({n}).png"
        n += 1
    return dest


class AppIconDialog(QDialog):
    def __init__(self, icons_dir: Path, app: str):
        super().__init__()
        self.icons_dir, self.app, self.saved = icons_dir, app, None
        self.setWindowTitle(f"Application icon — {app}")
        system = QCommandLinkButton("Choose from system", "An image on this computer")
        system.setIcon(QIcon.fromTheme("document-open"))
        system.clicked.connect(self.choose_from_system)
        internet = QCommandLinkButton("Choose from internet", "Icons (Iconify), free images (Openverse), or a link")
        internet.setIcon(QIcon.fromTheme("internet-web-browser"))
        internet.clicked.connect(self.choose_from_internet)
        cancel = QPushButton(QIcon.fromTheme("dialog-cancel"), "Cancel")
        cancel.clicked.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(f"<b style='font-size:13pt'>{app}</b>", textFormat=Qt.RichText))
        lay.addWidget(system)
        lay.addWidget(internet)
        lay.addWidget(cancel, alignment=Qt.AlignRight)
        self.setFixedWidth(420)

    def use(self, src: Path) -> None:
        """src, squared, as a PNG in the icons folder; then done."""
        try:
            img = F.make_square(F.load_image(src), SIZE)
            self.icons_dir.mkdir(parents=True, exist_ok=True)
            dest = free_name(self.icons_dir, self.app)
            if not img.save(str(dest), "PNG"):
                raise OSError(f"could not write {dest}")
        except Exception as e:
            QMessageBox.critical(self, "Application icon", f"Couldn't use that image:\n{e}")
            return
        self.saved = dest.name
        self.accept()

    def choose_from_system(self):
        src = choose_image(self, "Choose an icon image", F.last_pick_dir(), F.IMAGE_FILTER)
        if src:
            F.remember("last_pick_dir", str(Path(src).parent))
            self.use(Path(src))

    def choose_from_internet(self):
        from .folder_icon.picker import InternetPicker
        picker = InternetPicker(self, self.icons_dir)
        if picker.exec() != QDialog.Accepted or not picker.choice:
            return
        url, name, data = picker.choice
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            with tempfile.TemporaryDirectory() as tmp:   # downloaded there, then made the PNG
                src = (F.save_to_library(data, Path(tmp), name) if data
                       else F.download_to_library(url, Path(tmp), name))
                QApplication.restoreOverrideCursor()
                self.use(src)
        except Exception as e:
            QApplication.restoreOverrideCursor()
            QMessageBox.critical(self, "Application icon", f"Couldn't get that image:\n{e}")


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print("usage: app_icon ICONS_DIR APP_NAME", file=sys.stderr)
        return 2
    app = QApplication(argv)
    app.setApplicationName("Application icon")
    app.setWindowIcon(QIcon(str(APP_ICON)))     # its dialogs and message boxes too
    dlg = AppIconDialog(Path(argv[1]), argv[2])
    dlg.show()
    dlg.raise_()
    dlg.activateWindow()
    if sys.platform == "win32":     # started by CyanManager, in the background: Windows would
        from ..windows.win32 import take_foreground     # only flash its taskbar button
        take_foreground(int(dlg.winId()))
    dlg.exec()
    if not dlg.saved:
        return 1
    print(dlg.saved, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
