#!/usr/bin/env python3
"""SPEEDY: the window shown when the SPEEDY SSD gets mounted (CyanManager's "SPEEDY mounted"
function, fired by trigger.py next to it).

For now it only shows the drive (device, size, free space) and whether it is still mounted;
what it is for comes later.

Run it with a Python that has PySide6 (CyanManager's .venv does).
CyanManager waits for this window to close before it polls the trigger again.
It opens centred on the screen the mouse is on, on every virtual desktop (through
CyanManager's KWin bridge, as the phone window does).
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

sys.path.insert(0, str(Path(__file__).resolve().parent))
import trigger                      # noqa: E402

POLL_MS = 1500                      # how often it looks whether SPEEDY is still mounted
GREEN, RED = "#3c9", "#e55"
TITLE = "SPEEDY"

CENTER_ON_MOUSE = """
const c = workspace.cursorPos;
const s = workspace.screens.find(o => c.x >= o.geometry.x && c.x < o.geometry.x + o.geometry.width
                                   && c.y >= o.geometry.y && c.y < o.geometry.y + o.geometry.height)
          || workspace.activeScreen;
const w = workspace.windowList().find(w => w.pid === %d && w.normalWindow);
if (w) {
    const g = s.geometry, f = w.frameGeometry;
    w.frameGeometry = {x: Math.round(g.x + (g.width - f.width) / 2), y: Math.round(g.y + (g.height - f.height) / 2),
                       width: f.width, height: f.height};
    w.onAllDesktops = true;
    workspace.activeWindow = w;
}
__report(!!w);
"""


def center_on_mouse() -> None:
    try:
        from cyanmanager.platform.linux_kde.kwin import KWinBridge
        KWinBridge().run(CENTER_ON_MOUSE % os.getpid(), timeout=3)
    except Exception as e:          # not KDE, no CyanManager: it stays where KWin put it
        print(f"could not centre it on the mouse's screen: {e}", file=sys.stderr)


def human(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


class SpeedyWindow(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(TITLE)
        self.resize(460, 220)

        title = QLabel(TITLE)
        f = QFont(); f.setPointSize(18); f.setBold(True)
        title.setFont(f)
        self.state = QLabel()
        head = QHBoxLayout()
        head.addWidget(title); head.addStretch(1); head.addWidget(self.state)

        self.details = QLabel()
        self.details.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.open_btn = QPushButton("Open folder")
        self.open_btn.clicked.connect(lambda: subprocess.Popen(
            ["xdg-open", trigger.MOUNT_POINT], start_new_session=True,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        close_btn = QPushButton("Close")
        close_btn.clicked.connect(self.close)
        buttons = QHBoxLayout()
        buttons.addStretch(1); buttons.addWidget(self.open_btn); buttons.addWidget(close_btn)

        lay = QVBoxLayout(self)
        lay.addLayout(head)
        lay.addWidget(self.details)
        lay.addStretch(1)
        lay.addLayout(buttons)

        self.refresh()
        self.timer = QTimer(self, interval=POLL_MS, timeout=self.refresh)
        self.timer.start()

    def refresh(self) -> None:
        m = trigger.mounted()
        if m:
            self.state.setText(f"<span style='color:{GREEN}'>● mounted</span>")
            try:
                u = shutil.disk_usage(m["mount_point"])
                space = f"{human(u.free)} free of {human(u.total)}"
            except OSError as e:
                space = f"size unknown ({e.strerror})"
            self.details.setText(f"{m['mount_point']}  ·  {m['device']}  ·  {m['fstype']}<br>{space}")
        else:
            self.state.setText(f"<span style='color:{RED}'>● not mounted</span>")
            self.details.setText(f"{trigger.MOUNT_POINT} is not mounted any more.")
        self.open_btn.setEnabled(bool(m))


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("speedy-mounted")
    app.setDesktopFileName("speedy-mounted")
    w = SpeedyWindow()
    w.show()
    w.raise_()
    w.activateWindow()
    QTimer.singleShot(150, lambda: threading.Thread(target=center_on_mouse, daemon=True).start())
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
