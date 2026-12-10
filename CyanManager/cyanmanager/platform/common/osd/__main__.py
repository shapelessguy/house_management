"""The volume symbol's program: reads {"level": 0..1, "muted": bool, "text": "7"} lines on its
input (text: the number shown, by default the level in %) and
shows the symbol at the bottom of every screen, then fades it out; it quits when its input
ends, or when the screens change (OsdProcess starts it again). Never takes focus nor clicks.
"""
from __future__ import annotations

import json
import math
import sys
import threading
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, QVariantAnimation, Qt, Signal
from PySide6.QtGui import QGuiApplication, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QWidget

HERE = Path(__file__).parent
EDGE = 140          # px above the bottom of the screen's work area
HOLD_MS = 800       # shown this long, then
FADE_MS = 465       # it fades out in this long
UNITS = 16          # squares of the meter
METER_X, METER_Y = 33, 165
NUMBER_X, NUMBER_Y = 84, 15      # the volume in %, right-aligned in a box of 3 digits
SETTLE_MS = 1000    # the screens changed this long ago, and no more since: start anew


class Symbol(QWidget):
    def __init__(self, art: dict[str, QPixmap]):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
                         | Qt.X11BypassWindowManagerHint | Qt.WindowTransparentForInput
                         | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.art = art
        self.setFixedSize(art["volume"].size())
        self.level, self.muted, self.alpha, self.text = 0.0, False, 1.0, None

    def paintEvent(self, _):
        p = QPainter(self)
        p.setOpacity(self.alpha)
        p.drawPixmap(0, 0, self.art["mute" if self.muted else "volume"])
        if not self.muted:
            meter = self.art["meter"]
            n = min(UNITS, math.ceil(self.level * UNITS - 1e-9))
            if n > 0:
                # the whole meter, clipped: a cropped one is rescaled on a scaled screen,
                # and its squares shift by a pixel from one level to the next
                p.save()
                p.setClipRect(METER_X, METER_Y, meter.width() * n // UNITS, meter.height())
                p.drawPixmap(METER_X, METER_Y, meter)
                p.restore()
            self._number(p, self.text if self.text is not None else str(round(self.level * 100)))
        p.end()

    def _number(self, p: QPainter, text: str) -> None:
        digits = self.art["numbers"]
        w, h = digits.width(), digits.height() // 10
        text = "".join(c for c in text if c.isdigit())[-3:] or "0"
        x = NUMBER_X + w * (3 - len(text))
        for c in text:
            p.save()
            p.setClipRect(x, NUMBER_Y, w, h)
            p.drawPixmap(x, NUMBER_Y - h * int(c), digits)
            p.restore()
            x += w


class Osd(QObject):
    got = Signal(float, bool, object)
    done = Signal()

    def __init__(self):
        super().__init__()
        self.art = {k: QPixmap(str(HERE / f"{k}.png")) for k in ("volume", "mute", "meter", "numbers")}
        self.symbols: dict[str, Symbol] = {}
        self.hold = QTimer(singleShot=True, interval=HOLD_MS)
        self.hold.timeout.connect(self._fade)
        self.fade = QVariantAnimation(startValue=1.0, endValue=0.0, duration=FADE_MS)
        self.fade.valueChanged.connect(self._alpha)
        self.fade.finished.connect(self._hide)
        self.got.connect(self.show)

    def _windows(self) -> list[Symbol]:
        screens = {s.name(): s for s in QGuiApplication.screens()}
        for name in list(self.symbols):
            if name not in screens:
                self.symbols.pop(name).deleteLater()
        out = []
        for name, screen in screens.items():
            w = self.symbols.get(name) or self.symbols.setdefault(name, Symbol(self.art))
            g = screen.availableGeometry()
            w.move(g.x() + (g.width() - w.width()) // 2, g.y() + g.height() - EDGE - w.height())
            out.append(w)
        return out

    def show(self, level: float, muted: bool, text=None) -> None:
        self.fade.stop()
        for w in self._windows():
            w.level, w.muted, w.alpha, w.text = level, muted, 1.0, text
            w.show()
            w.raise_()
            w.update()
        self.hold.start()

    def _fade(self):
        self.fade.start()

    def _alpha(self, a):
        for w in self.symbols.values():
            w.alpha = float(a)
            w.update()

    def _hide(self):
        for w in self.symbols.values():
            w.hide()


def quit_on_new_layout(app: QApplication) -> None:
    """Quits once the screens settle after a change (one added or gone, a new size or scale):
    a program keeps the scale it started with, and on XWayland a screen turned on can change
    the scale of all of them (KWin's Xwayland scale follows the largest), which leaves every
    symbol too high and the wrong size. OsdProcess starts it again, and the new one reads
    the new layout."""
    settle = QTimer(singleShot=True, interval=SETTLE_MS)
    settle.timeout.connect(app.quit)
    app._settle = settle                      # kept alive with the app

    def follow(screen):
        for sig in (screen.geometryChanged, screen.logicalDotsPerInchChanged,
                    screen.physicalDotsPerInchChanged):
            sig.connect(settle.start)

    for s in app.screens():
        follow(s)
    app.screenAdded.connect(follow)
    app.screenAdded.connect(settle.start)
    app.screenRemoved.connect(settle.start)


def main() -> None:
    app = QApplication(sys.argv[:1])
    app.setQuitOnLastWindowClosed(False)
    osd = Osd()
    osd.done.connect(app.quit)
    quit_on_new_layout(app)

    def read():
        for line in sys.stdin:
            try:
                d = json.loads(line)
                text = d.get("text")
                osd.got.emit(float(d.get("level", 0)), bool(d.get("muted", False)),
                             str(text) if text is not None else None)
            except (ValueError, TypeError):
                continue
        osd.done.emit()                         # input ended: CyanManager is gone

    threading.Thread(target=read, daemon=True).start()
    app.exec()


if __name__ == "__main__":
    main()
