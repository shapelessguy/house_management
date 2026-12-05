"""The Timer's program, the old CyanManager's Timer (tools/Timer, WinForms) drawn again in Qt:
a "show" line on its input opens one (a timer not started yet gives way to it), and it says
"ring" on its output when one ends; it quits when its input ends.

A timer opens right below the mouse pointer. Where Qt cannot tell where the pointer is (an X11
window on Wayland), "show place" opens it unseen and says "opened <its title>": the platform
moves it there, and "reveal <its title>" shows it.

The timer: type a time (H:MM:SS, minutes selected first), Enter starts it, Esc closes it. Before
it starts it closes when it loses focus (a quick pop-up), but only once it had focus. When it ends
the digits blink red for 3 s and it closes. A label can be written under the time.
"""
from __future__ import annotations

import math
import sys
import threading
import time

from PySide6.QtCore import QObject, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QCursor, QFont, QFontMetricsF, QGuiApplication, QPainter, QPainterPath, QPalette, QPen
from PySide6.QtWidgets import QApplication, QLineEdit, QWidget

from cyanmanager.platform.common.timer import GAP

# the old Timer's colours (CyanManager's page)
BG = QColor(0x15, 0x1a, 0x20)
SURFACE = QColor(0x1b, 0x21, 0x29)
LINE = QColor(0x33, 0x3d, 0x4a)
TEXT = QColor(0xe7, 0xeb, 0xf0)
MUTED = QColor(0x74, 0x80, 0x8f)
ACCENT = QColor(0x2e, 0xc4, 0xd6)
BAD = QColor(0xff, 0x6b, 0x6b)

W, H, PAD = 360, 202, 20
TOP = 6             # below the old one's top edge: its header was cut close to it
CLOSE_AFTER_ALARM_MS = 3000
FAMILIES = ["Segoe UI", "Noto Sans", "Cantarell", "sans-serif"]


def alpha(c: QColor, a: int) -> QColor:
    out = QColor(c)
    out.setAlpha(a)
    return out


def font(pt: float, weight: QFont.Weight) -> QFont:
    """A WinForms size in points, as it is drawn at 96 DPI (pixels: the same on every screen)."""
    f = QFont()
    f.setFamilies(FAMILIES)
    f.setPixelSize(round(pt * 96 / 72))
    f.setWeight(weight)
    return f


def rounded(r: QRectF, radius: float) -> QPainterPath:
    p = QPainterPath()
    p.addRoundedRect(r, radius, radius)
    return p


class TimeDisplay(QWidget):
    """The big H:MM:SS. Before the start it is the editor: one field selected, digits typed into it
    (two fill it and move on), <- -> between fields, up/down or the wheel to change one, a click
    to pick one."""
    MAX = (99, 59, 59)

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.IBeamCursor)
        self.setToolTip("Type the time · ← → field · ↑ ↓ or wheel to change · Enter to start")
        self.vals = [0, 0, 0]
        self.field = 1             # minutes first, the usual case
        self.typed_one = False     # the selected field has one digit typed so far
        self.running = self.alert = self.blink = False
        self.shake_left = 0
        self.shake_t = QTimer(self, interval=30)
        self.shake_t.timeout.connect(self._shook)
        self.field_rects = [QRectF() for _ in range(3)]
        self.pressed_at = None
        self.digits_font = font(40, QFont.DemiBold)
        self.colon_font = font(36, QFont.Light)

    # ---- value
    def value(self) -> int:
        return self.vals[0] * 3600 + self.vals[1] * 60 + self.vals[2]

    def set_value(self, seconds: int) -> None:
        self.vals = [min(99, seconds // 3600), seconds // 60 % 60, seconds % 60]
        self.update()

    def set_running(self, on: bool) -> None:
        self.running = on
        self.setCursor(Qt.ArrowCursor if on else Qt.IBeamCursor)
        self.update()

    def shake(self) -> None:
        self.shake_left = 10
        self.shake_t.start()

    def _shook(self) -> None:
        self.shake_left -= 1
        if self.shake_left <= 0:
            self.shake_t.stop()
        self.update()

    # ---- editing
    def keyPressEvent(self, e) -> None:
        if self.running:
            return super().keyPressEvent(e)
        k = e.key()
        if k == Qt.Key_Left:
            self._select(max(0, self.field - 1))
        elif k == Qt.Key_Right:
            self._select(min(2, self.field + 1))
        elif k == Qt.Key_Up:
            self._step(+1)
        elif k == Qt.Key_Down:
            self._step(-1)
        elif k in (Qt.Key_Backspace, Qt.Key_Delete):
            self.vals[self.field] = 0
            self.typed_one = False
        elif Qt.Key_0 <= k <= Qt.Key_9:
            d = k - Qt.Key_0
            if not self.typed_one:
                self.vals[self.field] = d
                self.typed_one = True
            else:
                self.vals[self.field] = min(self.MAX[self.field], self.vals[self.field] * 10 + d)
                self.typed_one = False
                if self.field < 2:
                    self.field += 1
        else:
            return super().keyPressEvent(e)
        self.update()

    def _select(self, f: int) -> None:
        self.field, self.typed_one = f, False
        self.update()

    def _step(self, delta: int) -> None:
        n = self.MAX[self.field] + 1
        self.vals[self.field] = ((self.vals[self.field] + delta) % n + n) % n
        self.typed_one = False
        self.update()

    def _field_at(self, x: float) -> int:
        for i in range(3):
            if x < self.field_rects[i].right() + 6:
                return i
        return 2

    def mousePressEvent(self, e) -> None:
        self.setFocus()
        if e.button() != Qt.LeftButton:
            return
        self.pressed_at = e.position()
        if not self.running:
            self._select(self._field_at(e.position().x()))

    def mouseMoveEvent(self, e) -> None:
        # pressed and moved a few pixels: a drag of the window, not a click on a field
        p = self.pressed_at
        if p is not None and e.buttons() & Qt.LeftButton and \
                abs(e.position().x() - p.x()) + abs(e.position().y() - p.y()) > 4:
            self.pressed_at = None
            self.window().windowHandle().startSystemMove()

    def mouseReleaseEvent(self, e) -> None:
        self.pressed_at = None

    def wheelEvent(self, e) -> None:
        if self.running or not e.angleDelta().y():
            return
        self.field = self._field_at(e.position().x())
        self._step(+1 if e.angleDelta().y() > 0 else -1)

    def focusInEvent(self, e) -> None:
        super().focusInEvent(e)
        self.update()
        self.window().update()

    def focusOutEvent(self, e) -> None:
        super().focusOutEvent(e)
        self.update()
        self.window().update()

    # ---- drawing
    def paintEvent(self, _) -> None:
        g = QPainter(self)
        g.setRenderHint(QPainter.Antialiasing)
        g.setRenderHint(QPainter.TextAntialiasing)
        g.fillRect(self.rect(), BG)
        fm, cm = QFontMetricsF(self.digits_font), QFontMetricsF(self.colon_font)
        parts = [f"{v:02d}" for v in self.vals]
        dw, dh = fm.horizontalAdvance("00"), fm.height()
        cw, ch = cm.horizontalAdvance(":"), cm.height()
        gap = 10.0
        field_w = dw + gap * 2
        total_w = field_w * 3 + cw * 2
        x = (self.width() - total_w) / 2 + ((6 if self.shake_left % 2 == 0 else -6) if self.shake_left > 0 else 0)
        y = (self.height() - dh) / 2 - 2
        digit = (BAD if self.blink else alpha(BAD, 120)) if self.alert else ACCENT if self.running else TEXT
        for i in range(3):
            r = QRectF(x, y - 6, field_w, dh + 12)
            self.field_rects[i] = r
            selected = not self.running and self.hasFocus() and i == self.field
            if selected:
                path = rounded(r.toRect().toRectF().adjusted(0.5, 0.5, -0.5, -0.5), 10)
                g.fillPath(path, alpha(ACCENT, 36))
                g.setPen(QPen(alpha(ACCENT, 150), 1))
                g.drawPath(path)
            g.setFont(self.digits_font)
            g.setPen(ACCENT if selected else digit)
            g.drawText(QPointF(x + gap, y + fm.ascent()), parts[i])
            if selected and self.typed_one:
                # one digit typed: a caret under the field says the second is awaited
                g.fillRect(QRectF(x + gap, r.bottom() - 5, dw, 2), ACCENT)
            x += field_w
            if i < 2:
                g.setFont(self.colon_font)
                g.setPen(alpha(digit, 140) if self.running or self.alert else MUTED)
                g.drawText(QPointF(x, y + (dh - ch) / 2 - 6 + cm.ascent()), ":")
                x += cw
        g.end()


class Notes(QLineEdit):
    def focusInEvent(self, e) -> None:
        super().focusInEvent(e)
        self.window().notes_focus(True)

    def focusOutEvent(self, e) -> None:
        super().focusOutEvent(e)
        self.window().notes_focus(False)


class TimerWin(QWidget):
    def __init__(self, ring):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setFixedSize(W, H)
        self.setMouseTracking(True)
        self.ring = ring
        self.started = self.alerting = self.had_focus = self.close_hover = False
        self.end = self.total = self.alarm_time = 0.0

        self.display = TimeDisplay(self)
        # 8 px taller than the old one's, on the same middle: the selected field's frame fits in it
        self.display.setGeometry(PAD, TOP + 36, W - 2 * PAD, 94)
        self.notes = Notes(self)
        self.notes.setFrame(False)
        self.notes.setFont(font(10.5, QFont.Normal))
        self.notes.setPlaceholderText("Label (optional)")
        self._notes_colours(SURFACE)
        nh = self.notes.sizeHint().height()
        self.notes.setGeometry(PAD + 12, TOP + 146 + (32 - nh) // 2, W - 2 * PAD - 24, nh)
        self.setTabOrder(self.display, self.notes)

        self.tick = QTimer(self, interval=100)
        self.tick.timeout.connect(self.on_tick)

    def _notes_colours(self, bg: QColor) -> None:
        pal = self.notes.palette()
        pal.setColor(QPalette.Base, bg)
        pal.setColor(QPalette.Text, TEXT)
        pal.setColor(QPalette.PlaceholderText, MUTED)
        pal.setColor(QPalette.Highlight, ACCENT)
        pal.setColor(QPalette.HighlightedText, BG)
        self.notes.setPalette(pal)

    def notes_focus(self, on: bool) -> None:
        self._notes_colours(SURFACE if on or not self.started else BG)
        self.update()

    def open(self, placed_by_us: bool = True) -> None:
        """Right below the pointer, kept on its screen; or, unseen, for the platform to put there."""
        if placed_by_us:
            c = QCursor.pos()
            g = (QGuiApplication.screenAt(c) or QGuiApplication.primaryScreen()).availableGeometry()
            self.move(max(g.left(), min(c.x() - W // 2, g.right() + 1 - W)),
                      max(g.top(), min(c.y() + GAP, g.bottom() + 1 - H)))
        else:
            self.setWindowOpacity(0.0)
        self.show()
        if placed_by_us:
            self.reveal()

    def reveal(self) -> None:
        self.setWindowOpacity(1.0)
        self.raise_()
        self.activateWindow()
        self.display.setFocus()

    # ---- chrome: rounded corners with a border, the close button, dragging
    def close_rect(self) -> QRectF:
        return QRectF(W - 40, TOP + 8, 30, 26)

    def mousePressEvent(self, e) -> None:
        if e.button() != Qt.LeftButton:
            return
        if self.close_rect().contains(e.position()):
            self.close()
            return
        self.windowHandle().startSystemMove()

    def mouseMoveEvent(self, e) -> None:
        hover = self.close_rect().contains(e.position())
        if hover != self.close_hover:
            self.close_hover = hover
            self.update()

    def leaveEvent(self, _) -> None:
        if self.close_hover:
            self.close_hover = False
            self.update()

    def paintEvent(self, _) -> None:
        g = QPainter(self)
        g.setRenderHint(QPainter.Antialiasing)
        g.setRenderHint(QPainter.TextAntialiasing)
        win = rounded(QRectF(0.5, 0.5, W - 1, H - 1), 8)      # Windows 11's round corners, its border
        g.fillPath(win, BG)
        g.setPen(QPen(LINE, 1))
        g.drawPath(win)

        # header
        f = font(8.5, QFont.DemiBold)
        g.setFont(f)
        g.setPen(BAD if self.alerting else ACCENT if self.started else MUTED)
        head = "TIME'S UP" if self.alerting else "RUNNING" if self.started else "TIMER"
        # + GDI+'s own margin around a string, which the old one drew with
        g.drawText(QPointF(PAD - 2 + 3, TOP + 14 + QFontMetricsF(f).ascent() + 1), head)

        # close button
        cr = self.close_rect()
        if self.close_hover:
            g.fillPath(rounded(cr, 6), alpha(BAD, 40))
        pen = QPen(BAD if self.close_hover else MUTED, 2)
        pen.setCapStyle(Qt.RoundCap)
        g.setPen(pen)
        c, d = cr.center(), 5
        g.drawLine(QPointF(c.x() - d, c.y() - d), QPointF(c.x() + d, c.y() + d))
        g.drawLine(QPointF(c.x() + d, c.y() - d), QPointF(c.x() - d, c.y() + d))

        box = QRectF(PAD + 0.5, TOP + 146.5, W - 2 * PAD - 1, 32 - 1)
        if not self.started or self.notes.hasFocus():
            # the label's field (while running, only while it is being edited)
            path = rounded(box, 7)
            g.fillPath(path, SURFACE)
            g.setPen(QPen(ACCENT if self.notes.hasFocus() else LINE, 1))
            g.drawPath(path)
        if self.started:
            # how much is left, as a bar
            bar = QRectF(PAD, H - 18, W - 2 * PAD, 4)
            g.fillPath(rounded(bar, 2), SURFACE)
            left = 0.0 if self.alerting else max(0.0, min(1.0, (self.end - time.monotonic()) / self.total))
            if left > 0:
                g.fillPath(rounded(QRectF(bar.x(), bar.y(), max(bar.height(), bar.width() * left), bar.height()), 2), ACCENT)
        g.end()

    # ---- behaviour
    def changeEvent(self, e) -> None:
        super().changeEvent(e)
        if e.type() == e.Type.ActivationChange:
            if self.isActiveWindow():
                self.had_focus = True
            elif not self.started and self.had_focus:
                # a pop-up dismissed by clicking elsewhere; never before it had focus at all
                self.close()

    def keyPressEvent(self, e) -> None:
        self._key(e)

    def event(self, e) -> bool:
        # Enter and Esc before the fields see them (WinForms' ProcessCmdKey)
        if e.type() == e.Type.ShortcutOverride and self._key(e, peek=True):
            e.accept()
            return True
        return super().event(e)

    def _key(self, e, peek: bool = False) -> bool:
        k = e.key()
        enter = k in (Qt.Key_Return, Qt.Key_Enter)
        if self.started and self.notes.hasFocus() and (enter or k == Qt.Key_Escape):
            if not peek:
                self.display.setFocus()    # done editing the label: the timer keeps running
            return True
        if k == Qt.Key_Escape:
            if not peek:
                self.close()
            return True
        if enter and not self.started:
            if not peek:
                self.start()
            return True
        return False

    def start(self) -> None:
        t = self.display.value()
        if t <= 0:
            self.display.shake()
            return
        self.started = True
        self.total = float(t)
        self.end = time.monotonic() + t
        self.notes.setAlignment(Qt.AlignCenter)
        self.notes.setPlaceholderText("")     # running: no hint, the label is just clickable
        self._notes_colours(BG)
        self.display.set_running(True)
        self.display.setFocus()
        self.tick.start()
        self.on_tick()

    def on_tick(self) -> None:
        now = time.monotonic()
        if not self.alerting:
            left = self.end - now
            if left <= 0:
                self.alerting = True
                self.alarm_time = now
                self.display.set_value(0)
                self.display.alert = True
                self.ring()
            else:
                self.display.set_value(math.ceil(left))
        else:
            ms = (now - self.alarm_time) * 1000
            blink = ms % 600 < 300
            if blink != self.display.blink:
                self.display.blink = blink
                self.display.update()
            if ms > CLOSE_AFTER_ALARM_MS:
                self.close()
        self.update()

    def closeEvent(self, e) -> None:
        self.tick.stop()
        super().closeEvent(e)


class Timers(QObject):
    show = Signal(bool)
    reveal = Signal(str)
    done = Signal()

    def __init__(self):
        super().__init__()
        self.open: list[TimerWin] = []
        self.made = 0
        self.show.connect(self.new)
        self.reveal.connect(self.shown)

    def shown(self, title: str) -> None:
        for t in self.open:
            if t.windowTitle() == title:
                t.reveal()

    def new(self, placed_by_us: bool) -> None:
        # a timer not started yet gives way to the new one
        for t in [t for t in self.open if not t.started]:
            t.close()
        t = TimerWin(self.ring)
        self.made += 1
        t.setWindowTitle(f"Timer {self.made}")       # never seen (no title bar): how it is found
        self.open.append(t)
        t.destroyed.connect(lambda: self.open.remove(t))     # closed: it deletes itself
        t.open(placed_by_us)
        if not placed_by_us:
            QApplication.processEvents()
            print(f"opened {t.windowTitle()}", flush=True)

    @staticmethod
    def ring() -> None:
        print("ring", flush=True)


def main() -> None:
    app = QApplication(sys.argv[:1])
    app.setQuitOnLastWindowClosed(False)
    timers = Timers()
    timers.done.connect(app.quit)

    def read():
        for line in sys.stdin:
            cmd, _, arg = line.strip().partition(" ")
            if cmd == "show":
                timers.show.emit(arg != "place")
            elif cmd == "reveal":
                timers.reveal.emit(arg)
        timers.done.emit()                      # input ended: CyanManager is gone

    threading.Thread(target=read, daemon=True).start()
    app.exec()


if __name__ == "__main__":
    main()
