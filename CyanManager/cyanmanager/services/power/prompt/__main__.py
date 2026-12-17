"""The "still there?" window: one card centred on every screen, always on top, with the time
left; it quits when its input ends (CyanManager closes it) or the time is up.

    python -m cyanmanager.services.power.prompt TITLE TEXT SECONDS   (TEXT: "{left}" = M:SS left)
"""
from __future__ import annotations

import sys
import threading
import time

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import QApplication, QWidget

BG, LINE, TEXT, ACCENT = QColor(0x15, 0x1a, 0x20, 245), QColor(0x2e, 0xc4, 0xd6), QColor(0xe7, 0xeb, 0xf0), \
    QColor(0x2e, 0xc4, 0xd6)
W, H = 380, 180


class Card(QWidget):
    def __init__(self, title: str, text: str):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
                         | Qt.X11BypassWindowManagerHint | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setFixedSize(W, H)
        self.title, self.text, self.left = title, text, ""

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(LINE, 2))
        p.setBrush(BG)
        p.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 16, 16)
        lines = self.text.replace("{left}", self.left).split("\n")
        rows = [(self.title, 18, True, ACCENT, 16, 34), (lines[0], 13, False, TEXT, 54, 26)]
        if len(lines) > 1:
            rows.append((lines[1], 40, True, ACCENT, 84, 76))
        for text, pt, bold, color, y, h in rows:
            f = QFont()
            f.setPointSize(pt)
            f.setBold(bold)
            p.setFont(f)
            p.setPen(color)
            p.drawText(0, y, W, h, Qt.AlignCenter, text)
        p.end()


class Ended(QObject):
    now = Signal()


def main() -> int:
    title, text, seconds = sys.argv[1], sys.argv[2], int(sys.argv[3])
    app = QApplication(sys.argv[:1])
    cards = []
    for screen in QGuiApplication.screens():
        c = Card(title, text)
        g = screen.geometry()
        c.move(g.x() + (g.width() - W) // 2, g.y() + (g.height() - H) // 2)
        c.show()
        cards.append(c)
    end = time.monotonic() + seconds

    def tick():
        left = max(0, round(end - time.monotonic()))
        for c in cards:
            c.left = f"{left // 60}:{left % 60:02d}"
            c.update()
        if left <= 0:
            app.quit()
    timer = QTimer()
    timer.timeout.connect(tick)
    timer.start(1000)
    tick()

    ended = Ended()
    ended.now.connect(app.quit)
    threading.Thread(target=lambda: (sys.stdin.read(), ended.now.emit()), daemon=True).start()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
