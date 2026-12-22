"""Alarm windows for the DLR-toolkit server (PySide6), on the screen the mouse is on, centred, on top.

At most one window shows at any time, and each belongs to the day it opened on: at midnight it closes.
No window while the last read of Prime Web failed (no connection): it comes once a read works again.

    book in     8:00-12:00, nothing booked today yet. "Sign in" books KOMMEN. Closes at 12:00.
                Not on days off (weekend, holiday, absent: Booking.day_off), nor after "Skip today",
                which holds for the day, restarts included (skipped_day.txt).
    book out    booked in and 8 h worked (credited, as the page counts). "Sign out" books GEHEN.
    auto out    at 9:40 h worked the server books GEHEN by itself; failed, it tries again every
                5 minutes, 5 tries in all. A window says what happened.

"Remind me later" (or Esc) hides the window for SNOOZE_MIN minutes. Booking from the page closes a
window too: the alarms read the same state, every few seconds.
"""
from __future__ import annotations

import threading
import time
from datetime import date, datetime
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QCursor, QGuiApplication
from PySide6.QtWidgets import (QApplication, QFrame, QGraphicsDropShadowEffect, QHBoxLayout, QLabel,
                               QPushButton, QVBoxLayout, QWidget)

MORNING_FROM, MORNING_UNTIL = 8 * 60, 12 * 60    # minutes after midnight
SIGN_OUT_AFTER = 8 * 60                          # worked minutes
AUTO_OUT_AFTER = 9 * 60 + 40
AUTO_TRIES, AUTO_RETRY_SECONDS = 5, 5 * 60
SNOOZE_MIN = 15
TICK_MS = 5000
CARD_WIDTH = 480
SKIP_FILE = Path(__file__).with_name("skipped_day.txt")     # the day "Skip today" was clicked on

CYAN, TEXT, MUTED, PANEL, PANEL2, LINE, ERR = (
    "#22d3ee", "#e6edf3", "#8b98a5", "#12161c", "#1b2129", "#2a323c", "#f87171")
STYLE = f"""
QFrame#card {{ background: {PANEL}; border: 2px solid {CYAN}; border-radius: 14px; }}
QLabel {{ color: {TEXT}; font-family: 'Segoe UI'; background: transparent; border: 0; }}
QLabel#title {{ font-size: 22px; font-weight: 700; }}
QLabel#big {{ color: {CYAN}; font-family: 'Cascadia Mono', Consolas, monospace; font-size: 46px; font-weight: 600; }}
QLabel#status {{ color: {ERR}; font-size: 13px; background: #2a1618; border-radius: 8px; padding: 8px 10px; }}
QPushButton {{ font-family: 'Segoe UI'; font-size: 14px; font-weight: 600; min-height: 40px; padding: 0 22px;
              border-radius: 9px; border: 1px solid {LINE}; background: {PANEL2}; color: {TEXT}; }}
QPushButton:hover {{ border-color: {CYAN}; }}
QPushButton#main {{ background: {CYAN}; color: #071016; border: 0; }}
QPushButton#main:hover {{ background: #67e8f9; }}
QPushButton#main:disabled {{ background: {LINE}; color: {MUTED}; }}
"""


def _hm(minutes: float) -> str:
    m = int(minutes)
    return f"{m // 60}:{m % 60:02d}"


def _short(error: str | None) -> str | None:
    """A PowerShell error's first line, not its whole trace."""
    if not error:
        return None
    line = error.strip().splitlines()[0]
    return line if len(line) <= 160 else line[:157] + "…"


def _label(name: str, wrap: bool = False) -> QLabel:
    lab = QLabel(objectName=name)
    lab.setWordWrap(wrap)
    lab.setTextInteractionFlags(Qt.NoTextInteraction)
    return lab


class AlarmWindow(QWidget):
    """A card with a cyan border on a transparent, frameless, always-on-top window (room for its shadow):
    a title, a time, two buttons."""

    def __init__(self, kind: str, main: str | None, on_main, on_later, on_skip=None):
        super().__init__(None, Qt.Window | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.kind, self.day = kind, date.today()
        self.on_later = on_later
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setStyleSheet(STYLE)
        self.setWindowTitle("DLR-toolkit")

        card = QFrame(objectName="card")
        card.setFixedWidth(CARD_WIDTH)
        card.setGraphicsEffect(QGraphicsDropShadowEffect(blurRadius=48, xOffset=0, yOffset=10,
                                                         color=QColor(0, 0, 0, 170)))
        outer = QVBoxLayout(self)
        outer.setContentsMargins(28, 22, 28, 34)
        outer.addWidget(card)

        self.title = _label("title")
        self.big = _label("big")
        self.big.hide()
        self.status = _label("status", wrap=True)
        self.status.hide()

        buttons = QHBoxLayout()
        buttons.setSpacing(10)
        buttons.addStretch(1)
        self.skip = None
        if on_skip:
            self.skip = QPushButton("Skip today")
            self.skip.setCursor(Qt.PointingHandCursor)
            self.skip.clicked.connect(on_skip)
            buttons.addWidget(self.skip)
        self.later = QPushButton("Remind me later" if main else "OK")
        self.later.setCursor(Qt.PointingHandCursor)
        self.later.clicked.connect(lambda: self.on_later(self))
        buttons.addWidget(self.later)
        self.main = None
        if main:
            self.main = QPushButton(main, objectName="main")
            self.main.setCursor(Qt.PointingHandCursor)
            self.main.clicked.connect(on_main)
            self.main.setDefault(True)
            buttons.addWidget(self.main)

        box = QVBoxLayout(card)
        box.setContentsMargins(28, 22, 28, 22)
        box.setSpacing(10)
        box.addWidget(self.title)
        box.addWidget(self.big)
        box.addWidget(self.status)
        box.addSpacing(8)
        box.addLayout(buttons)

    def set_content(self, title: str, big: str = "") -> None:
        changed = self.title.text() != title or self.big.text() != big
        self.title.setText(title)
        self.big.setText(big)
        if self.big.isHidden() == bool(big):
            self.big.setVisible(bool(big))
            changed = True
        if changed:
            self._fit()

    def set_status(self, text: str | None) -> None:
        text = text or ""
        if self.status.text() != text:
            self.status.setText(text)
            self.status.setVisible(bool(text))
            self._fit()

    def set_busy(self, label: str | None, idle_label: str) -> None:
        if self.main:
            self.main.setEnabled(label is None)
            self.main.setText(label or idle_label)
        self.later.setEnabled(label is None)
        if self.skip:
            self.skip.setEnabled(label is None)

    def _fit(self) -> None:
        """Size to the content (wrapped text included), still centred where it was."""
        centre = self.geometry().center() if self.isVisible() else None
        self.layout().activate()
        self.adjustSize()
        if centre is not None:
            self.move(centre.x() - self.width() // 2, centre.y() - self.height() // 2)

    def pop(self) -> None:
        """Centred on the screen the mouse is on, in front."""
        self._fit()
        screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        g = screen.availableGeometry()
        self.move(g.center().x() - self.width() // 2, g.center().y() - self.height() // 2)
        self.show()
        self.raise_()
        self.activateWindow()

    def keyPressEvent(self, e) -> None:
        if e.key() == Qt.Key_Escape and self.later.isEnabled():
            self.on_later(self)
        else:
            super().keyPressEvent(e)


class Alarms:
    def __init__(self, booking):
        self.booking = booking
        self.window: AlarmWindow | None = None
        self.snoozed: dict[str, tuple[date, float]] = {}    # kind -> (day, until timestamp)
        self.dismissed: dict[str, date] = {}                  # info windows seen, per day
        self.skipped: str | None = self._read_skipped()       # ISO day without the book-in window
        self.busy: str | None = None                          # "in" / "out" while a click books
        self.click_error: str | None = None
        self.auto = {"day": None, "tries": 0, "next": 0.0, "running": False, "result": None, "error": None}
        self.timer = QTimer()
        self.timer.timeout.connect(self.tick)

    def start(self) -> None:
        self.timer.start(TICK_MS)
        QTimer.singleShot(0, self.tick)

    # ------------------------------------------------------------ what is due

    def _snoozed(self, kind: str, today: date) -> bool:
        day, until = self.snoozed.get(kind, (None, 0.0))
        return day == today and time.time() < until

    def _read_skipped(self) -> str | None:
        if self.booking.source.fake:
            return None                                       # trying the page leaves the real day alone
        try:
            return SKIP_FILE.read_text(encoding="utf-8").strip()
        except (OSError, UnicodeDecodeError):
            return None

    def _due(self, now: datetime) -> str | None:
        """The window that should be up now, or None."""
        b, today = self.booking, now.date()
        if not b.raw or b.read_date() != today:
            return None                                       # not read yet today: nothing known
        if b.error:
            return None                                       # the last read failed: no connection, no alarm
        a = self.auto
        if a["day"] == today and a["result"] and self.dismissed.get("auto") != today:
            return "auto"                                     # signed out by itself / gave up: say so
        minute = now.hour * 60 + now.minute
        booked_in = bool(b.raw.get("Eingebucht"))
        if booked_in and b.worked_min(now) >= SIGN_OUT_AFTER:
            return None if self._snoozed("out", today) else "out"
        if (MORNING_FROM <= minute < MORNING_UNTIL and not booked_in and not b.raw.get("Buchungen")
                and not b.day_off() and self.skipped != today.isoformat()
                and not self._snoozed("in", today)):
            return "in"
        return None

    # ------------------------------------------------------------ the loop

    def tick(self) -> None:
        now = datetime.now()
        if self.auto["day"] != now.date():
            self.auto = {"day": now.date(), "tries": 0, "next": 0.0, "running": False, "result": None, "error": None}
        self._auto_sign_out(now)

        due = self._due(now)
        w = self.window
        if w and (w.day != now.date() or w.kind != due):
            if not (self.busy == w.kind and w.day == now.date()):     # a click still booking: wait for it
                self._close()
        if due and not self.window:
            self.window = self._make(due)
            self._update(self.window, now)        # filled before it shows: sized to its content
            self.window.pop()
        elif self.window:
            self._update(self.window, now)

    def _make(self, kind: str) -> AlarmWindow:
        self.click_error = None
        if kind == "in":
            return AlarmWindow("in", "Sign in", lambda: self._click("in"), self._later, self._skip)
        if kind == "out":
            return AlarmWindow("out", "Sign out", lambda: self._click("out"), self._later)
        return AlarmWindow("auto", None, None, self._later)

    def _update(self, w: AlarmWindow, now: datetime) -> None:
        b, a = self.booking, self.auto
        if w.kind == "in":
            w.set_content("Book in?")
            w.set_busy("Signing in…" if self.busy == "in" else None, "Sign in")
            w.set_status(_short(self.click_error))
        elif w.kind == "out":
            w.set_content("Time to sign out", _hm(b.worked_min(now)))
            w.set_busy("Signing out…" if self.busy == "out" or a["running"] else None, "Sign out")
            w.set_status(_short(self.click_error) or (
                f"Automatic sign-out failed ({a['tries']}/{AUTO_TRIES}): {_short(a['error'])}"
                if a["error"] else None))
        elif a["result"] == "done":
            w.set_content(f"Signed out automatically at {a['at']:%H:%M}", _hm(AUTO_OUT_AFTER))
        else:
            w.set_content("Automatic sign-out failed: sign out yourself", _hm(b.worked_min(now)))
            w.set_status(_short(a["error"]))

    def _close(self) -> None:
        if self.window:
            self.window.close()
            self.window.deleteLater()
            self.window = None

    def _later(self, w: AlarmWindow) -> None:
        if w.kind == "auto":
            self.dismissed["auto"] = w.day
        else:
            self.snoozed[w.kind] = (w.day, time.time() + SNOOZE_MIN * 60)
        self._close()
        self.tick()

    def _skip(self) -> None:
        """No book-in window for the rest of the day the window opened on."""
        if not self.window:
            return
        self.skipped = self.window.day.isoformat()
        if not self.booking.source.fake:
            try:
                SKIP_FILE.write_text(self.skipped, encoding="utf-8")
            except OSError:
                pass                                          # still skipped until a restart
        self._close()
        self.tick()

    # ------------------------------------------------------------ booking

    def _click(self, direction: str) -> None:
        if self.busy:
            return
        self.busy, self.click_error = direction, None
        self.tick()

        def run():
            self.booking.book(direction)
            b = self.booking
            ok = b.raw is not None and bool(b.raw.get("Eingebucht")) == (direction == "in")
            if not ok:
                self.click_error = b.book_error or b.error or "Prime Web did not record it"
            self.busy = None
        threading.Thread(target=run, daemon=True).start()

    def _auto_sign_out(self, now: datetime) -> None:
        a, b = self.auto, self.booking
        if a["running"] or a["result"] or a["tries"] >= AUTO_TRIES or time.time() < a["next"]:
            return
        if not (b.raw and b.read_date() == now.date() and b.raw.get("Eingebucht")
                and b.worked_min(now) >= AUTO_OUT_AFTER):
            return
        a["running"] = True
        a["tries"] += 1

        def run():
            b.book("out", auto=True)
            a["at"] = datetime.now()
            if b.raw is not None and not b.raw.get("Eingebucht"):
                a["result"], a["error"] = "done", None
            else:
                a["error"] = b.book_error or b.error or "Prime Web did not record it"
                a["next"] = time.time() + AUTO_RETRY_SECONDS
                if a["tries"] >= AUTO_TRIES:
                    a["result"] = "failed"
            a["running"] = False
        threading.Thread(target=run, daemon=True).start()


def run(booking) -> None:
    """Qt's loop on this (the main) thread until the process ends."""
    app = QApplication.instance() or QApplication([])
    app.setQuitOnLastWindowClosed(False)
    alarms = Alarms(booking)
    alarms.start()
    app.exec()
