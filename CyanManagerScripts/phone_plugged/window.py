#!/usr/bin/env python3
"""Phone backup: the window shown when the Galaxy S25 is plugged in (CyanManager's
"Phone plugged in" function, fired by trigger.py next to it).

Left: the phone's files, as a tree with check boxes. Right: where they go on the PC and
what to do (Backup now...). A backup copies the ticked files and folders from the phone
to the destination folder, one way only (backup.py): nothing on the phone is touched.
What is ticked and the destination are remembered.

Run it with a Python that has PySide6 (CyanManager's .venv does).
CyanManager waits for this window to close before it polls the trigger again.

It opens centred on the screen the mouse is on, on every virtual desktop: on Wayland a
window cannot place itself, so once shown it asks KWin to move it (through CyanManager's
KWin bridge).
"""
from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from pathlib import Path

from PySide6.QtCore import QObject, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QFont, QIcon, QPainter, QPen, QStandardItem, QStandardItemModel
from PySide6.QtWidgets import (QApplication, QFileDialog, QFrame, QHBoxLayout, QHeaderView, QLabel, QListWidget,
                               QProgressBar, QPushButton, QSplitter, QTreeView, QVBoxLayout, QWidget)

sys.path.insert(0, str(Path(__file__).resolve().parent))
import backup                       # noqa: E402
import trigger                      # noqa: E402
from backup import Entry            # noqa: E402

POLL_MS = 1500                      # how often the window looks whether the phone is still there
OK, UNPLUGGED, NO_FILES = "ok", "unplugged", "no_files"     # the link, as the poll sees it
GREEN, RED, AMBER = "#3c9", "#e55", "#e9a23b"

TITLE = "Galaxy S25"
PATH_ROLE = Qt.ItemDataRole.UserRole + 1
DIR_ROLE = Qt.ItemDataRole.UserRole + 2
LOADED_ROLE = Qt.ItemDataRole.UserRole + 3     # a folder whose content is in the tree
PLACEHOLDER_ROLE = Qt.ItemDataRole.UserRole + 4 # "Loading…" under a folder not read yet
LOADING_ROLE = Qt.ItemDataRole.UserRole + 5     # a folder being read now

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


def human(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"


class Bus(QObject):
    """Signals from the worker threads to the window (Qt delivers them on its thread)."""
    top = Signal(object, str)                # the phone's top folder: entries or None, error
    waiting = Signal(str)                    # the phone not reachable yet: why
    link = Signal(str, str)                  # the poll: OK, UNPLUGGED, NO_FILES or "adb", and adb's state
    folder = Signal(str, object, str)        # a folder's entries (path, entries or None, error)
    counted = Signal(int, object, str)       # what is ticked (generation, (files, to copy) or None, error)
    progress = Signal(int, int, str)
    finished = Signal(object, str)           # Result or None, error


class Spinner(QWidget):
    """A small turning arc: something is being worked out."""

    def __init__(self, size: int = 16):
        super().__init__()
        self.setFixedSize(size, size)
        self._angle = 0
        self._timer = QTimer(self, interval=40, timeout=self._turn)
        self.hide()

    def start(self) -> None:
        self.show()
        self._timer.start()

    def stop(self) -> None:
        self._timer.stop()
        self.hide()

    def _turn(self) -> None:
        self._angle = (self._angle + 24) % 360
        self.update()

    def paintEvent(self, _ev) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(self.palette().highlight().color(), 2)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        r = QRectF(2, 2, self.width() - 4, self.height() - 4)
        p.drawArc(r, -self._angle * 16, 270 * 16)


class BackupWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"{TITLE} · backup")
        self.setWindowIcon(QIcon.fromTheme("smartphone"))
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint)
        self.resize(1100, 700)

        self.cfg = backup.load_config()
        self.connected = False
        self.items: dict[str, QStandardItem] = {}     # path -> its row's name item
        self.busy = False
        self._cancel = False
        self._backing_up = False
        self._closing = False
        self._propagating = False
        self._count_gen = 0
        self.bus = Bus()
        self.bus.top.connect(self._top_listed)
        self.bus.waiting.connect(lambda text: self.device.setText(text))
        self.bus.link.connect(self._link_changed)
        self.link = OK                  # what the last poll saw (the first look: refresh())
        self._polling = False
        self.bus.folder.connect(self._folder_listed)
        self.bus.counted.connect(self._counted)
        self.bus.progress.connect(self._progress)
        self.bus.finished.connect(self._finished)

        # ---------------------------------------------------------- left: the phone's files
        self.model = QStandardItemModel(0, 3)
        self.model.setHorizontalHeaderLabels(["Name", "Size", "Modified"])
        self.model.itemChanged.connect(self._item_changed)
        self.view = QTreeView()
        self.view.setModel(self.model)
        self.view.setUniformRowHeights(True)
        self.view.setAlternatingRowColors(True)
        self.view.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.view.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.view.header().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.view.header().setStretchLastSection(False)
        self.view.expanded.connect(self._expanded)
        self.tree_label = QLabel("Phone · internal storage")
        self.tree_label.setStyleSheet("font-weight: bold;")
        left = QWidget()
        ll = QVBoxLayout(left); ll.setContentsMargins(0, 0, 0, 0)
        ll.addWidget(self.tree_label)
        ll.addWidget(self.view, 1)

        # ---------------------------------------------------------- right: where, and what to do
        head = QLabel(f"{TITLE} backup")
        f = QFont(); f.setPointSize(14); f.setBold(True)
        head.setFont(f)
        self.device = QLabel("…")
        self.device.setWordWrap(True)
        self.device_spinner = Spinner()
        device_row = QHBoxLayout(); device_row.setSpacing(6)
        device_row.addWidget(self.device_spinner, 0, Qt.AlignmentFlag.AlignTop)
        device_row.addWidget(self.device, 1)

        self.dest = QLabel()
        self.dest.setWordWrap(True)
        self.dest.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        choose = QPushButton(QIcon.fromTheme("folder-open"), "Choose…")
        choose.clicked.connect(self.choose_dest)
        open_dest = QPushButton(QIcon.fromTheme("system-file-manager"), "Open")
        open_dest.clicked.connect(self.open_dest)
        dest_buttons = QHBoxLayout(); dest_buttons.addWidget(choose); dest_buttons.addWidget(open_dest); dest_buttons.addStretch(1)

        self.selection = QLabel()
        self.spinner = Spinner()
        sel_row = QHBoxLayout(); sel_row.setSpacing(6)
        sel_row.addWidget(self.spinner); sel_row.addWidget(self.selection, 1)
        self._count_timer = QTimer(self, singleShot=True, interval=250, timeout=self._count)
        self.backup_btn = QPushButton(QIcon.fromTheme("document-save"), "Backup now")
        self.backup_btn.setDefault(True)
        self.backup_btn.setMinimumHeight(36)
        self.backup_btn.clicked.connect(self.start_backup)
        self.refresh_btn = QPushButton(QIcon.fromTheme("view-refresh"), "Refresh the list")
        self.refresh_btn.clicked.connect(self.refresh)
        self.none_btn = QPushButton("Untick everything")
        self.none_btn.clicked.connect(self.untick_all)
        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.clicked.connect(self.cancel)
        self.cancel_btn.hide()

        self.bar = QProgressBar()
        self.bar.hide()
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.last = QLabel()
        self.last.setWordWrap(True)
        self.last.setStyleSheet("color: palette(placeholder-text);")
        self.problems = QListWidget()
        self.problems.hide()

        close = QPushButton("Close")
        close.clicked.connect(self.close)

        right = QWidget()
        right.setMinimumWidth(300)
        rl = QVBoxLayout(right)
        rl.addWidget(head)
        rl.addLayout(device_row)
        rl.addWidget(self._line())
        rl.addWidget(QLabel("<b>Backup to</b>"))
        rl.addWidget(self.dest)
        rl.addLayout(dest_buttons)
        rl.addWidget(self._line())
        rl.addWidget(QLabel("<b>Ticked</b>"))
        rl.addLayout(sel_row)
        rl.addSpacing(6)
        rl.addWidget(self.backup_btn)
        rl.addWidget(self.refresh_btn)
        rl.addWidget(self.none_btn)
        rl.addWidget(self.cancel_btn)
        rl.addWidget(self.bar)
        rl.addWidget(self.status)
        rl.addWidget(self.problems, 1)
        rl.addStretch(1)
        rl.addWidget(self.last)
        rl.addWidget(close, 0, Qt.AlignmentFlag.AlignRight)

        split = QSplitter()
        split.addWidget(left)
        split.addWidget(right)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 1)
        split.setSizes([760, 340])
        lay = QVBoxLayout(self)
        lay.addWidget(split)

        self._show_dest()
        self._show_last()
        self.refresh()
        self._poll_timer = QTimer(self, interval=POLL_MS, timeout=self._poll)
        self._poll_timer.start()

    @staticmethod
    def _line() -> QFrame:
        line = QFrame(); line.setFrameShape(QFrame.Shape.HLine); line.setFrameShadow(QFrame.Shadow.Sunken)
        return line

    # ---------------------------------------------------------- listing (a folder when it is opened)

    def refresh(self) -> None:
        if self.busy:
            return
        self._set_busy(True, "")
        self.device.setText("Connecting to the phone…")
        self.device_spinner.start()

        def waiting(state: str) -> None:
            if state != "device":
                self.bus.waiting.emit("Waiting for the phone… " + ("" if state == "missing" else backup.explain(state)))

        def work():
            try:
                backup.wait_for_device(30, on_state=waiting, cancelled=lambda: self._closing)
                self.bus.top.emit(backup.list_dir(backup.ROOT), "")
            except Exception as e:
                self.bus.top.emit(None, str(e))
        threading.Thread(target=work, daemon=True).start()

    def _top_listed(self, entries: list[Entry] | None, error: str) -> None:
        self._set_busy(False)
        self.device_spinner.stop()
        if self.link not in (OK,):      # unplugged meanwhile: the poll says so
            return
        if entries is None:
            self._set_connected(False)
            self.device.setText(f"<span style='color:{RED}'>{error}</span><br>“Refresh the list” tries again.")
            return
        self._set_connected(True)
        self.device.setText(f"<span style='color:{GREEN}'>●</span> Connected by USB")
        self.model.blockSignals(True)
        self.model.removeRows(0, self.model.rowCount())
        self.items = {}
        root = self.model.invisibleRootItem()
        for e in entries:
            root.appendRow(self._row(e, self._state_from_selection(e.path)))
        self.model.blockSignals(False)
        self.model.layoutChanged.emit()
        self.view.setColumnWidth(0, 420)
        self._show_selection()

    def _state_from_selection(self, path: str) -> Qt.CheckState:
        """What the saved selection says of a path whose parent is not wholly ticked or unticked."""
        sel = self.cfg["selected"]
        if path in sel:
            return Qt.CheckState.Checked
        if any(p.startswith(path + "/") for p in sel):
            return Qt.CheckState.PartiallyChecked
        return Qt.CheckState.Unchecked

    def _row(self, e: Entry, state: Qt.CheckState) -> list[QStandardItem]:
        name = QStandardItem(QIcon.fromTheme("folder" if e.is_dir else "text-x-generic"), e.name)
        name.setCheckable(True)
        name.setEditable(False)
        name.setData(e.path, PATH_ROLE)
        name.setData(e.is_dir, DIR_ROLE)
        name.setData(not e.is_dir, LOADED_ROLE)
        name.setCheckState(state)
        if e.is_dir:                            # its arrow, until it is opened
            wait = QStandardItem("Loading…")
            wait.setEditable(False)
            wait.setEnabled(False)
            wait.setData(True, PLACEHOLDER_ROLE)
            name.appendRow(wait)
        size = QStandardItem("" if e.is_dir else human(e.size))
        size.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        when = QStandardItem(time.strftime("%Y-%m-%d %H:%M", time.localtime(e.mtime)) if e.mtime else "")
        for x in (size, when):
            x.setEditable(False)
        self.items[e.path] = name
        return [name, size, when]

    def _expanded(self, index) -> None:
        item = self.model.itemFromIndex(index)
        if item is None or item.data(LOADED_ROLE) or item.data(PLACEHOLDER_ROLE) is True:
            return
        path = item.data(PATH_ROLE)
        if item.data(LOADING_ROLE):
            return
        item.setData(True, LOADING_ROLE)

        def work():
            try:
                self.bus.folder.emit(path, backup.list_dir(path), "")
            except Exception as e:
                self.bus.folder.emit(path, None, str(e))
        threading.Thread(target=work, daemon=True).start()

    def _folder_listed(self, path: str, entries: list[Entry] | None, error: str) -> None:
        item = self.items.get(path)
        if item is None:                        # refreshed meanwhile
            return
        item.setData(False, LOADING_ROLE)
        if entries is None:
            item.child(0).setText(f"Could not read it: {error}")
            return
        state = item.checkState()
        self.model.blockSignals(True)
        item.removeRows(0, item.rowCount())
        for e in entries:
            s = state if state != Qt.CheckState.PartiallyChecked else self._state_from_selection(e.path)
            item.appendRow(self._row(e, s))
        item.setData(True, LOADED_ROLE)
        self.model.blockSignals(False)
        self.model.layoutChanged.emit()
        if not entries:
            self.view.collapse(self.model.indexFromItem(item))

    # ---------------------------------------------------------- is the phone still there?

    def _poll(self) -> None:
        """Off the Qt thread: the USB bus (is it plugged in, with file transfer on) and adb."""
        if self._polling:
            return
        self._polling = True

        def work():
            try:
                phones = trigger.find_phones()
                if not phones:
                    self.bus.link.emit(UNPLUGGED, "")
                elif not any(p["files"] for p in phones):
                    self.bus.link.emit(NO_FILES, "")
                else:
                    state = backup.device_state()
                    self.bus.link.emit(OK if state == "device" else "adb", state)
            except Exception as e:
                self.bus.link.emit("adb", str(e))
            finally:
                self._polling = False
        threading.Thread(target=work, daemon=True).start()

    def _link_changed(self, link: str, state: str) -> None:
        before, self.link = self.link, link
        if link == before and link != "adb":
            return
        if link == OK:
            if before != OK and not self.busy:      # back: read it again
                self.refresh()
            return
        # gone (or not usable): say it plainly, and nothing can be ticked or backed up
        if self.busy and self._backing_up:
            self._cancel = True
        self.device_spinner.stop()
        self._set_connected(False)
        if link == UNPLUGGED:
            text = (f"<span style='color:{RED}; font-size:15pt'>● Unplugged</span><br>"
                    "Plug the phone in to go on: the list comes back by itself.")
        elif link == NO_FILES:
            text = (f"<span style='color:{AMBER}; font-size:15pt'>● File transfer is off</span><br>"
                    "On the phone, choose “Transferring files” for USB.")
        else:
            text = f"<span style='color:{AMBER}; font-size:15pt'>● Not reachable</span><br>{backup.explain(state)}"
        self.device.setText(text)

    def _set_connected(self, on: bool) -> None:
        self.connected = on
        self.view.setEnabled(on and not self.busy)
        self.refresh_btn.setEnabled(on and not self.busy)
        self.none_btn.setEnabled(on and not self.busy)
        self.tree_label.setText("Phone · internal storage" + ("" if on else "  (not connected)"))
        self._show_selection()

    # ---------------------------------------------------------- ticking

    @staticmethod
    def _kids(item: QStandardItem) -> list[QStandardItem]:
        """Its rows of files and folders (not the "Loading…" one)."""
        return [item.child(r) for r in range(item.rowCount()) if item.child(r).data(PLACEHOLDER_ROLE) is not True]

    def _item_changed(self, item: QStandardItem) -> None:
        if self._propagating or item.column() != 0 or item.data(PLACEHOLDER_ROLE) is True:
            return
        self._propagating = True
        self.model.blockSignals(True)
        try:
            state = item.checkState()
            if state != Qt.CheckState.PartiallyChecked:
                self._set_all(item, state)
            p = item.parent()
            while p is not None:
                kids = {k.checkState() for k in self._kids(p)}
                p.setCheckState(kids.pop() if len(kids) == 1 else Qt.CheckState.PartiallyChecked)
                p = p.parent()
        finally:
            self.model.blockSignals(False)
            self._propagating = False
        self.view.viewport().update()
        self._save_selection()

    def _set_all(self, item: QStandardItem, state: Qt.CheckState) -> None:
        stack = [item]
        while stack:
            it = stack.pop()
            it.setCheckState(state)
            stack.extend(self._kids(it))

    def untick_all(self) -> None:
        root = self.model.invisibleRootItem()
        self.model.blockSignals(True)
        for it in self._kids(root):
            self._set_all(it, Qt.CheckState.Unchecked)
        self.model.blockSignals(False)
        self.view.viewport().update()
        self._save_selection()

    def _current_selection(self) -> list[str]:
        """The fewest paths that say what is ticked: a whole folder by its own path (so what
        it gets later is backed up too), a partly ticked one by what it holds; a partly
        ticked folder not opened yet keeps what was saved for it."""
        old, out = self.cfg["selected"], []
        stack = self._kids(self.model.invisibleRootItem())
        while stack:
            it = stack.pop()
            path = it.data(PATH_ROLE)
            if it.checkState() == Qt.CheckState.Checked:
                out.append(path)
            elif it.checkState() == Qt.CheckState.PartiallyChecked:
                if it.data(LOADED_ROLE):
                    stack.extend(self._kids(it))
                else:
                    out.extend(p for p in old if p.startswith(path + "/"))
        return sorted(set(out))

    def _save_selection(self) -> None:
        if self.connected:
            self.cfg["selected"] = self._current_selection()
            backup.save_config(self.cfg)
        self._show_selection()

    def _show_selection(self) -> None:
        """The total of what is ticked: worked out on the phone, in the background."""
        self.backup_btn.setEnabled(self.connected and bool(self.cfg["selected"]) and not self.busy)
        if not self.connected:
            self.selection.setText("")
            self.spinner.stop()
            return
        if not self.cfg["selected"]:
            self._count_gen += 1
            self.spinner.stop()
            self.selection.setText("Nothing ticked")
            return
        self.spinner.start()
        self.selection.setText("Counting…")
        self._count_timer.start()       # ticks in a row: counted once, when they stop

    def _count(self) -> None:
        self._count_gen += 1
        gen, paths, dest = self._count_gen, list(self.cfg["selected"]), Path(self.cfg["destination"])

        def work():
            try:
                files = backup.resolve_files(paths)
                todo = [f for f in files if not backup.up_to_date(dest, f)]     # what Backup now would copy
                self.bus.counted.emit(gen, (files, todo), "")
            except Exception as e:
                self.bus.counted.emit(gen, None, str(e))
        threading.Thread(target=work, daemon=True).start()

    def _counted(self, gen: int, found: tuple[list[Entry], list[Entry]] | None, error: str) -> None:
        if gen != self._count_gen:      # ticked again meanwhile: a newer count is coming
            return
        self.spinner.stop()
        if found is None:
            self.selection.setText(f"<span style='color:#e55'>{error}</span>")
            return
        files, todo = found
        text = f"{len(files):,} files · {human(sum(f.size for f in files))}"
        if not files:
            pass
        elif not todo:
            text += "<br><span style='color:#3c9'>All already backed up</span>"
        else:
            text += f"<br><b>{len(todo):,} new or changed · {human(sum(f.size for f in todo))}</b> to copy"
        self.selection.setText(text)

    # ---------------------------------------------------------- destination

    def _show_dest(self) -> None:
        self.dest.setText(self.cfg["destination"])

    def choose_dest(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Backup the phone's files to", self.cfg["destination"])
        if d:
            self.cfg["destination"] = d
            backup.save_config(self.cfg)
            self._show_dest()
            self._show_selection()          # what is new depends on where it goes

    def open_dest(self) -> None:
        d = Path(self.cfg["destination"])
        d.mkdir(parents=True, exist_ok=True)
        subprocess.Popen(["xdg-open", str(d)], start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    # ---------------------------------------------------------- backup

    def start_backup(self) -> None:
        if self.busy or not self.connected or not self.cfg["selected"]:
            return
        paths = list(self.cfg["selected"])
        dest = Path(self.cfg["destination"])
        self._cancel = False
        self.problems.clear(); self.problems.hide()
        self._set_busy(True, "Backing up…")
        self._backing_up = True
        self.cancel_btn.show()
        self.bar.setRange(0, 1000); self.bar.setValue(0); self.bar.show()
        self._started = time.monotonic()

        def work():
            try:
                self.bus.progress.emit(0, 0, "Reading the ticked folders…")
                files = backup.resolve_files(paths)          # as they are now
                res = backup.backup(files, dest, progress=self.bus.progress.emit, cancelled=lambda: self._cancel)
                self.bus.finished.emit(res, "")
            except Exception as e:
                self.bus.finished.emit(None, str(e))
        threading.Thread(target=work, daemon=True).start()

    def cancel(self) -> None:
        self._cancel = True
        self.status.setText("Stopping after the current files…")

    def _progress(self, done: int, total: int, what: str) -> None:
        """done, total: bytes (total 0: not known yet)."""
        if not total:
            self.bar.setRange(0, 0)         # moving to and fro: working
            self.status.setText(what)
            return
        self.bar.setRange(0, 1000)
        self.bar.setValue(int(1000 * done / total))
        self.bar.setFormat(f"{human(done)} / {human(total)}  (%p%)")
        secs = time.monotonic() - self._started
        speed = done / secs if secs > 1 and done else 0
        left = f" · {int((total - done) / speed // 60)} min {int((total - done) / speed % 60)} s left" if speed else ""
        self.status.setText(f"{what}\n{human(speed)}/s{left}" if speed else what)

    def _finished(self, res: backup.Result | None, error: str) -> None:
        self._set_busy(False)
        self.cancel_btn.hide()
        self.bar.hide()
        if res is None:
            if self.link != OK:
                error = "the phone was unplugged"
            self.status.setText(f"<span style='color:#e55'>Backup failed: {error}</span>")
            return
        why = "Stopped, the phone was unplugged" if res.cancelled and self.link != OK else "Cancelled"
        text = (f"{why if res.cancelled else 'Done'}: {res.copied:,} copied ({human(res.bytes)}), "
                f"{res.skipped:,} already up to date" + (f", {len(res.failed)} failed" if res.failed else ""))
        self.status.setText(text)
        if res.failed:
            self.problems.addItems(res.failed)
            self.problems.show()
        self.cfg["last"] = {"at": time.time(), "text": text}
        backup.save_config(self.cfg)
        self._show_last()

    def _show_last(self) -> None:
        last = self.cfg.get("last")
        if last:
            self.last.setText(f"Last backup {time.strftime('%Y-%m-%d %H:%M', time.localtime(last['at']))}: {last['text']}")

    def _set_busy(self, busy: bool, text: str = "") -> None:
        self.busy = busy
        if not busy:
            self._backing_up = False
        self.refresh_btn.setEnabled(not busy)
        self.none_btn.setEnabled(not busy and self.connected)
        self.view.setEnabled(not busy and self.connected)
        if busy:
            self.backup_btn.setEnabled(False)
            self.status.setText(text)
        else:
            self._show_selection()

    def closeEvent(self, ev) -> None:
        self._cancel = True          # a backup running stops after the current files
        self._closing = True
        super().closeEvent(ev)


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("phone-plugged")
    app.setDesktopFileName("phone-plugged")
    w = BackupWindow()
    w.show()
    w.raise_()
    w.activateWindow()
    # once KWin has the window: moved off the Qt thread (the bridge waits for KWin's answer)
    QTimer.singleShot(150, lambda: threading.Thread(target=center_on_mouse, daemon=True).start())
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
