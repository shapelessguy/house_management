#!/usr/bin/env python3
"""The window shown when the Galaxy S25 is plugged in (CyanManager's "Phone plugged in"
function, fired by trigger.py next to it): what is plugged in, its files in Dolphin.

Run it with a Python that has PySide6 (CyanManager's .venv does).
CyanManager waits for this window to close before it polls the trigger again.

It opens centred on the screen the mouse is on, on every virtual desktop: on Wayland a
window cannot place itself,
so once shown it asks KWin to move it (through CyanManager's KWin bridge).
"""
from __future__ import annotations

import shutil
import os
import subprocess
import sys
import threading
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QFont, QIcon
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

sys.path.insert(0, str(Path(__file__).resolve().parent))
from trigger import find_phones     # noqa: E402

TITLE = "Galaxy S25"

# KWin: this process's window, centred on the screen under the cursor, on every virtual
# desktop, and in front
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


class PhoneWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"{TITLE} plugged in")
        self.setWindowIcon(QIcon.fromTheme("smartphone"))
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint)
        self.setMinimumWidth(380)

        icon = QLabel()
        icon.setPixmap(QIcon.fromTheme("smartphone").pixmap(56, 56))
        head = QLabel(f"{TITLE} plugged in")
        f = QFont(); f.setPointSize(15); f.setBold(True)
        head.setFont(f)
        self.details = QLabel()
        self.details.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.details.setStyleSheet("color: palette(placeholder-text);")

        top = QHBoxLayout()
        top.addWidget(icon)
        text = QVBoxLayout(); text.addWidget(head); text.addWidget(self.details)
        top.addLayout(text, 1)

        files = QPushButton(QIcon.fromTheme("system-file-manager"), "Open its files")
        files.clicked.connect(self.open_files)
        files.setEnabled(shutil.which("dolphin") is not None)
        close = QPushButton("Close")
        close.setDefault(True)
        close.clicked.connect(self.close)
        buttons = QHBoxLayout(); buttons.addStretch(1); buttons.addWidget(files); buttons.addWidget(close)

        lay = QVBoxLayout(self)
        lay.addLayout(top)
        lay.addSpacing(8)
        lay.addLayout(buttons)

        self.refresh()
        self.timer = QTimer(self, interval=2000, timeout=self.refresh)   # unplugged: it says so
        self.timer.start()

    def refresh(self) -> None:
        phones = find_phones()
        if not phones:
            self.details.setText("Unplugged.")
            return
        p = phones[0]
        speed = f" · {int(p['speed']) // 1000} Gbit/s" if p["speed"].isdigit() and int(p["speed"]) >= 1000 \
            else (f" · {p['speed']} Mbit/s" if p["speed"] else "")
        files = "File transfer on" if p["files"] else "No file transfer (charging only)"
        self.details.setText(f"{p['manufacturer']} {p['product']}{speed}\n{files}\n"
                             f"USB {p['vendor']}:{p['product_id']} · port {p['port']}"
                             + (f"\nSerial {p['serial']}" if p["serial"] else ""))

    def open_files(self) -> None:
        subprocess.Popen(["dolphin", "mtp:/"], start_new_session=True,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("phone-plugged")
    app.setDesktopFileName("phone-plugged")
    w = PhoneWindow()
    w.show()
    w.raise_()
    w.activateWindow()
    # once KWin has the window: moved off the Qt thread (the bridge waits for KWin's answer)
    QTimer.singleShot(150, lambda: threading.Thread(target=center_on_mouse, daemon=True).start())
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
