#!/usr/bin/env python3
"""Steam automation: CyanManager's "Steam automation" application.

Left: the queue, every game folder of the libraries. Up to N titles (Settings → Workers)
are processed at the same time: SteamGridDB, downloads, the Steam store, the exe. A title
that needs a choice (which exe, which icon) waits under "Choose…" without holding a
worker; pick it on the right and it goes on.

Bottom right, into Steam:
  Add missing  only what Steam has not got yet (nothing overwritten, nothing deleted)
  Replace      Steam's non-Steam shortcuts and grid artwork rewritten from the games
Both need Steam closed: it is closed and started again around them.

Run it with a Python that has PySide6, requests, vdf and icoextract (CyanManager's .venv).
"""
from __future__ import annotations

import os
import subprocess
import sys
import threading
from collections import deque
from pathlib import Path

from PySide6.QtCore import QObject, QSize, Qt, Signal
from PySide6.QtGui import QAction, QColor, QFont, QIcon, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QDialog, QDialogButtonBox, QFileDialog,
                               QFormLayout, QGroupBox, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QMenu, QMessageBox, QPlainTextEdit, QPushButton, QSizePolicy, QSpinBox,
                               QSplitter, QStackedWidget, QTableWidget, QTableWidgetItem, QToolBar, QVBoxLayout,
                               QWidget)

sys.path.insert(0, str(Path(__file__).resolve().parent))
import core                                     # noqa: E402
from core import Job                            # noqa: E402

TITLE = "Steam automation"
COLORS = {core.QUEUED: "#9aa", core.WORKING: "#4ab3f4", core.NEED_EXE: "#e9a23b", core.NEED_ICON: "#e9a23b",
          core.DONE: "#3c9", core.ALREADY: "#3c9", core.NOT_FOUND: "#d98", core.FAILED: "#e55",
          core.SKIPPED: "#888"}
ICON_FILE = Path(__file__).resolve().parent / "icon.png"


class Bus(QObject):
    """Worker threads → the window (Qt delivers on its own thread)."""
    changed = Signal(object)            # a Job
    ended = Signal(object)              # a Job whose worker is done
    scanned = Signal(object, str)       # list of Jobs or None, error
    steam_log = Signal(str)
    steam_done = Signal(str)


# ─────────────────────────────────────────────────────────────────────────────
# Settings
# ─────────────────────────────────────────────────────────────────────────────

class SettingsDialog(QDialog):
    """Two parts: what Windows and Linux share (in the repository's settings.json), and
    what is this PC's own (its section of the file, and the API key kept outside it)."""
    LIB_COLS = ["Folder (from the root)", "Rename to official name", "On this PC"]

    def __init__(self, parent, s: dict):
        super().__init__(parent)
        self.setWindowTitle(f"{TITLE} · settings")
        self.resize(820, 700)
        self.s = dict(s)

        # ------------------------------------------------------------ shared
        self.workers = QSpinBox(); self.workers.setRange(1, 16); self.workers.setValue(s["workers"])

        self.libs = QTableWidget(0, len(self.LIB_COLS))
        self.libs.setHorizontalHeaderLabels(self.LIB_COLS)
        h = self.libs.horizontalHeader()
        for c, mode in enumerate((QHeaderView.ResizeMode.Stretch, QHeaderView.ResizeMode.ResizeToContents,
                                  QHeaderView.ResizeMode.Stretch)):
            h.setSectionResizeMode(c, mode)
        self.libs.verticalHeader().hide()
        self.libs.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        add_lib = QPushButton(QIcon.fromTheme("list-add"), "Add…")
        add_lib.clicked.connect(self._new_lib)
        del_lib = QPushButton(QIcon.fromTheme("list-remove"), "Remove")
        del_lib.clicked.connect(lambda: self.libs.removeRow(self.libs.currentRow()))
        lib_btns = QHBoxLayout(); lib_btns.addWidget(add_lib); lib_btns.addWidget(del_lib); lib_btns.addStretch(1)

        self.vr = QTableWidget(0, 2)
        self.vr.setHorizontalHeaderLabels(["Game name (as found on SteamGridDB)", "VR"])
        self.vr.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.vr.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.vr.verticalHeader().hide()
        for name, on in s["vr_overrides"].items():
            self._add_vr(name, bool(on))
        add_vr = QPushButton(QIcon.fromTheme("list-add"), "Add")
        add_vr.clicked.connect(lambda: (self._add_vr("", True), self.vr.editItem(self.vr.item(self.vr.rowCount() - 1, 0))))
        del_vr = QPushButton(QIcon.fromTheme("list-remove"), "Remove")
        del_vr.clicked.connect(lambda: self.vr.removeRow(self.vr.currentRow()))
        vr_btns = QHBoxLayout(); vr_btns.addWidget(add_vr); vr_btns.addWidget(del_vr); vr_btns.addStretch(1)

        shared = QGroupBox("Windows and Linux")
        sl = QVBoxLayout(shared)
        f1 = QFormLayout(); f1.addRow("Workers (titles at once)", self.workers); sl.addLayout(f1)
        sl.addWidget(QLabel("<b>Libraries</b> (folders of game folders, relative to each system's root)"))
        sl.addWidget(self.libs, 2)
        sl.addLayout(lib_btns)
        sl.addWidget(QLabel("<b>VR overrides</b> (instead of asking the Steam store)"))
        sl.addWidget(self.vr, 1)
        sl.addLayout(vr_btns)

        # ------------------------------------------------------------ this PC
        self.root = QLineEdit(s["root"])
        self.root.setPlaceholderText("/run/media/<user>/PANGEA" if core.IS_LINUX else "F:\\")
        self.root.editingFinished.connect(self._refresh_here)
        root_browse = QPushButton(QIcon.fromTheme("folder-open"), "…")
        root_browse.clicked.connect(lambda: (self._pick_dir(self.root, "The root of the libraries"), self._refresh_here()))
        root_row = QHBoxLayout(); root_row.addWidget(self.root, 1); root_row.addWidget(root_browse)
        self.key = QLineEdit(s["api_key"])
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        self.key.setToolTip(f"Kept on this PC only, not in the repository:\n{core.SECRETS}")
        show = QCheckBox("Show")
        show.toggled.connect(lambda on: self.key.setEchoMode(QLineEdit.EchoMode.Normal if on else QLineEdit.EchoMode.Password))
        key_row = QHBoxLayout(); key_row.addWidget(self.key, 1); key_row.addWidget(show)

        self.user = QLineEdit(s["steam_user_path"])
        try:
            self.user.setPlaceholderText(f"Automatic: {core.steam_user_dir({'steam_user_path': ''})}")
        except Exception as e:
            self.user.setPlaceholderText(f"Automatic ({e})")
        browse = QPushButton(QIcon.fromTheme("folder-open"), "…")
        browse.clicked.connect(lambda: self._pick_dir(self.user, "Steam's userdata/<id> folder"))
        user_row = QHBoxLayout(); user_row.addWidget(self.user, 1); user_row.addWidget(browse)
        self.proton = QLineEdit(s["proton"])
        self.proton.setPlaceholderText("empty: Steam's default")

        mine = QGroupBox(f"This PC only ({'Linux' if core.IS_LINUX else 'Windows'})")
        f2 = QFormLayout(mine)
        f2.addRow("Root", root_row)
        f2.addRow("SteamGridDB API key", key_row)
        f2.addRow("Steam user folder", user_row)
        if core.IS_LINUX:
            f2.addRow("Proton for the shortcuts", self.proton)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        for lib in s["libraries"]:
            self._add_lib(lib)

        lay = QVBoxLayout(self)
        lay.addWidget(shared, 1)
        lay.addWidget(mine)
        lay.addWidget(buttons)

    def _pick_dir(self, edit: QLineEdit, caption: str) -> None:
        d = QFileDialog.getExistingDirectory(self, caption, edit.text() or str(Path.home()))
        if d:
            edit.setText(d)

    def _checkbox_item(self, on: bool) -> QTableWidgetItem:
        it = QTableWidgetItem()
        it.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
        it.setCheckState(Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)
        return it

    def _add_lib(self, lib: dict) -> None:
        r = self.libs.rowCount(); self.libs.insertRow(r)
        it = QTableWidgetItem(lib.get("folder", ""))
        it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEditable)
        self.libs.setItem(r, 0, it)
        self.libs.setItem(r, 1, self._checkbox_item(bool(lib.get("change_folder_name"))))
        here = QTableWidgetItem(); here.setFlags(here.flags() & ~Qt.ItemFlag.ItemIsEditable)
        self.libs.setItem(r, 2, here)
        self._refresh_here()

    def _refresh_here(self) -> None:
        root = self.root.text().strip()
        for r in range(self.libs.rowCount()):
            p = core.library_path({"folder": self.libs.item(r, 0).text()}, root)
            it = self.libs.item(r, 2)
            ok = p is not None and p.is_dir()
            it.setText(str(p) + ("" if ok else "  (not found)") if p else "no root set")
            it.setForeground(QColor("#3c9" if ok else "#e55"))

    def _new_lib(self) -> None:
        root = self.root.text().strip()
        if not root:
            QMessageBox.information(self, TITLE, "Set this PC's root first: the libraries are folders inside it.")
            return
        d = QFileDialog.getExistingDirectory(self, "A folder of game folders", root)
        if not d:
            return
        rel = core.relative_to_root(Path(d), root)
        if rel is None:
            QMessageBox.warning(self, TITLE, f"{d} is not inside the root ({root}).")
            return
        self._add_lib({"folder": rel, "change_folder_name": False})

    def _add_vr(self, name: str, on: bool) -> None:
        r = self.vr.rowCount(); self.vr.insertRow(r)
        self.vr.setItem(r, 0, QTableWidgetItem(name))
        self.vr.setItem(r, 1, self._checkbox_item(on))

    def result_settings(self) -> dict:
        s = dict(self.s)
        s["api_key"] = self.key.text().strip()
        s["steam_user_path"] = self.user.text().strip()
        s["workers"] = self.workers.value()
        s["proton"] = self.proton.text().strip()
        s["root"] = self.root.text().strip()
        s["libraries"] = [{"folder": self.libs.item(r, 0).text(),
                           "change_folder_name": self.libs.item(r, 1).checkState() == Qt.CheckState.Checked}
                          for r in range(self.libs.rowCount())]
        s["vr_overrides"] = {self.vr.item(r, 0).text().strip(): self.vr.item(r, 1).checkState() == Qt.CheckState.Checked
                             for r in range(self.vr.rowCount()) if self.vr.item(r, 0) and self.vr.item(r, 0).text().strip()}
        return s


# ─────────────────────────────────────────────────────────────────────────────
# The window
# ─────────────────────────────────────────────────────────────────────────────

class Window(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(TITLE)
        if ICON_FILE.exists():
            self.setWindowIcon(QIcon(str(ICON_FILE)))
        self.resize(1280, 780)

        self.settings = core.load_settings()
        self.jobs: list[Job] = []
        self.rows: dict[int, int] = {}          # id(job) -> table row
        self.todo: deque[Job] = deque()         # waiting for a worker
        self.running: set[int] = set()          # id(job) of those being worked on
        self.go = False                         # Start pressed (choices made go on even when paused)
        self.steam_busy = False
        self.bus = Bus()
        self.bus.changed.connect(self._job_changed)
        self.bus.ended.connect(self._job_ended)
        self.bus.scanned.connect(self._scanned)
        self.bus.steam_log.connect(lambda t: self.log.appendPlainText(t))
        self.bus.steam_done.connect(self._steam_done)

        # ------------------------------------------------------------ toolbar
        bar = QToolBar()
        bar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.a_scan = bar.addAction(QIcon.fromTheme("view-refresh"), "Scan libraries", self.rescan)
        bar.addSeparator()
        self.a_start = bar.addAction(QIcon.fromTheme("media-playback-start"), "Start", self.start)
        self.a_pause = bar.addAction(QIcon.fromTheme("media-playback-pause"), "Pause", self.pause)
        self.a_retry = bar.addAction(QIcon.fromTheme("edit-redo"), "Retry failed", self.retry_failed)
        self.a_icons = bar.addAction(QIcon.fromTheme("preferences-desktop-icons"), "Folder icons", self.folder_icons)
        self.a_icons.setToolTip("Every done title's icon as its folder's icon (Dolphin and Explorer), "
                                "as Folder Icon's “Choose from system” does")
        bar.addSeparator()
        self.hide_done = QCheckBox("Hide done")
        self.hide_done.toggled.connect(self._apply_filter)
        bar.addWidget(self.hide_done)
        spacer = QWidget(); spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        bar.addWidget(spacer)
        bar.addAction(QIcon.fromTheme("configure"), "Settings", self.open_settings)

        # ------------------------------------------------------------ the queue
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Title", "Library", "Status", "Now"])
        h = self.table.horizontalHeader()
        h.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        h.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        h.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        h.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.table.setColumnWidth(0, 300)
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.itemSelectionChanged.connect(self._show_selected)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._menu)

        # ------------------------------------------------------------ right: the selected title
        self.d_title = QLabel("—")
        f = QFont(); f.setPointSize(14); f.setBold(True)
        self.d_title.setFont(f)
        self.d_title.setWordWrap(True)
        self.d_folder = QLabel()
        self.d_folder.setWordWrap(True)
        self.d_folder.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.d_folder.setStyleSheet("color: palette(placeholder-text);")
        self.d_cover = QLabel()
        self.d_cover.setFixedSize(150, 225)
        self.d_cover.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.d_cover.setStyleSheet("border: 1px solid palette(mid);")
        self.d_facts = QLabel()
        self.d_facts.setWordWrap(True)
        self.d_facts.setAlignment(Qt.AlignmentFlag.AlignTop)
        top = QHBoxLayout(); top.addWidget(self.d_cover); top.addWidget(self.d_facts, 1)

        # choices
        self.choice = QStackedWidget()
        self.choice.addWidget(QWidget())                         # 0: nothing to choose
        exe_page = QWidget(); el = QVBoxLayout(exe_page); el.setContentsMargins(0, 0, 0, 0)
        el.addWidget(QLabel("<b>Which one starts the game?</b>"))
        self.exe_list = QListWidget()
        self.exe_list.itemDoubleClicked.connect(lambda _it: self._choose_exe())
        el.addWidget(self.exe_list, 1)
        eb = QHBoxLayout()
        b = QPushButton(QIcon.fromTheme("dialog-ok"), "Use this"); b.clicked.connect(self._choose_exe); eb.addWidget(b)
        b = QPushButton("No exe"); b.clicked.connect(lambda: self._choose_exe(none=True)); eb.addWidget(b)
        eb.addStretch(1)
        el.addLayout(eb)
        self.choice.addWidget(exe_page)                          # 1: exe
        icon_page = QWidget(); il = QVBoxLayout(icon_page); il.setContentsMargins(0, 0, 0, 0)
        il.addWidget(QLabel("<b>No icon found: choose an image</b>"))
        self.icon_list = QListWidget()
        self.icon_list.setViewMode(QListWidget.ViewMode.IconMode)
        self.icon_list.setIconSize(QSize(64, 64))
        self.icon_list.setGridSize(QSize(110, 100))
        self.icon_list.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.icon_list.setWordWrap(True)
        self.icon_list.itemDoubleClicked.connect(lambda _it: self._choose_icon())
        il.addWidget(self.icon_list, 1)
        ib = QHBoxLayout()
        b = QPushButton(QIcon.fromTheme("dialog-ok"), "Use this"); b.clicked.connect(self._choose_icon); ib.addWidget(b)
        b = QPushButton(QIcon.fromTheme("document-open"), "Other file…"); b.clicked.connect(self._choose_icon_file); ib.addWidget(b)
        b = QPushButton("No icon"); b.clicked.connect(lambda: self._choose_icon(none=True)); ib.addWidget(b)
        ib.addStretch(1)
        il.addLayout(ib)
        self.choice.addWidget(icon_page)                         # 2: icon

        self.d_log = QPlainTextEdit(); self.d_log.setReadOnly(True)
        self.d_log.setMaximumBlockCount(500)
        self.next_btn = QPushButton(QIcon.fromTheme("go-next"), "Next title waiting for me")
        self.next_btn.clicked.connect(self._next_waiting)

        detail = QWidget(); dl = QVBoxLayout(detail)
        dl.addWidget(self.d_title)
        dl.addWidget(self.d_folder)
        dl.addLayout(top)
        dl.addWidget(self.choice, 3)
        dl.addWidget(QLabel("<b>Log</b>"))
        dl.addWidget(self.d_log, 2)
        dl.addWidget(self.next_btn)

        # ------------------------------------------------------------ Steam
        self.add_btn = QPushButton(QIcon.fromTheme("list-add"), "Add missing")
        self.add_btn.setToolTip("Adds to Steam only what it has not got: titles with no shortcut yet, and artwork "
                                "files missing from its grid folder. Nothing is overwritten or deleted.")
        self.add_btn.setMinimumHeight(34)
        self.add_btn.clicked.connect(lambda: self.to_steam(False))
        self.replace_btn = QPushButton(QIcon.fromTheme("edit-copy"), "Replace")
        self.replace_btn.setToolTip("Rewrites Steam's non-Steam shortcuts and every file of its grid folder from the "
                                    "games' custom_info.json. Nothing is searched or downloaded.")
        self.replace_btn.setMinimumHeight(34)
        self.replace_btn.clicked.connect(lambda: self.to_steam(True))
        sb = QHBoxLayout(); sb.addWidget(self.add_btn); sb.addWidget(self.replace_btn)
        self.log = QPlainTextEdit(); self.log.setReadOnly(True); self.log.setMaximumBlockCount(2000)
        steam = QWidget(); sl = QVBoxLayout(steam)
        sl.addWidget(QLabel("<b>Into Steam</b>"))
        sl.addLayout(sb)
        sl.addWidget(self.log, 1)

        right = QSplitter(Qt.Orientation.Vertical)
        right.addWidget(detail); right.addWidget(steam)
        right.setSizes([560, 220])
        split = QSplitter()
        split.addWidget(self.table); split.addWidget(right)
        split.setSizes([760, 520])

        self.summary = QLabel()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.addWidget(bar)
        lay.addWidget(split, 1)
        lay.addWidget(self.summary)

        self._update_buttons()
        self._show_selected()
        if not self.settings["libraries"] or not self.settings["api_key"]:
            self.summary.setText("Set the API key and the libraries in Settings first.")
        else:
            self.rescan()

    # ------------------------------------------------------------ queue table

    def rescan(self) -> None:
        if self.running:
            QMessageBox.information(self, TITLE, "Wait for the titles being worked on to finish (or Pause) first.")
            return
        self.go = False
        self.todo.clear()
        self.summary.setText("Scanning the libraries…")
        self.a_scan.setEnabled(False)
        s = dict(self.settings)

        def work():
            try:
                self.bus.scanned.emit(core.scan(s), "")
            except Exception as e:
                self.bus.scanned.emit(None, str(e))
        threading.Thread(target=work, daemon=True).start()

    def _scanned(self, jobs: list[Job] | None, error: str) -> None:
        self.a_scan.setEnabled(True)
        if jobs is None:
            self.summary.setText(f"Scan failed: {error}")
            return
        self.jobs = jobs
        self.rows = {}
        self.table.setRowCount(0)
        self.table.setRowCount(len(jobs))
        for r, j in enumerate(jobs):
            self.rows[id(j)] = r
            self._paint(j)
            if j.state == core.QUEUED:
                self.todo.append(j)
        self._apply_filter()
        self._update_buttons()
        self._show_selected()

    def _paint(self, j: Job) -> None:
        r = self.rows.get(id(j))
        if r is None:
            return
        cells = [j.title, j.library.name, j.state, j.step]
        for c, text in enumerate(cells):
            it = self.table.item(r, c)
            if it is None:
                it = QTableWidgetItem(); self.table.setItem(r, c, it)
            it.setText(text)
            if c == 0:
                it.setToolTip(str(j.folder))
            if c == 2:
                it.setForeground(QColor(COLORS.get(j.state, "#aaa")))
                b = it.font(); b.setBold(j.state in core.WAITING_FOR_USER); it.setFont(b)
        if self.hide_done.isChecked():
            self.table.setRowHidden(r, j.state in (core.DONE, core.ALREADY))

    def _apply_filter(self) -> None:
        for j in self.jobs:
            r = self.rows[id(j)]
            self.table.setRowHidden(r, self.hide_done.isChecked() and j.state in (core.DONE, core.ALREADY))

    def _update_buttons(self) -> None:
        counts: dict[str, int] = {}
        for j in self.jobs:
            counts[j.state] = counts.get(j.state, 0) + 1
        waiting = sum(counts.get(s, 0) for s in core.WAITING_FOR_USER)
        parts = [f"{len(self.jobs)} titles"]
        for state in (core.WORKING, core.QUEUED, core.DONE, core.ALREADY, core.NOT_FOUND, core.FAILED, core.SKIPPED):
            if counts.get(state):
                parts.append(f"{counts[state]} {state.lower()}")
        if waiting:
            parts.append(f"<b style='color:#e9a23b'>{waiting} waiting for you</b>")
        parts.append(f"workers {len(self.running)}/{self.settings['workers']}" + ("" if self.go else " · paused"))
        self.summary.setText(" · ".join(parts))
        self.a_start.setEnabled(not self.go and bool(self.todo))
        self.a_pause.setEnabled(self.go)
        self.a_retry.setEnabled(any(j.state in (core.FAILED, core.NOT_FOUND) for j in self.jobs))
        self.next_btn.setEnabled(waiting > 0)
        self.add_btn.setEnabled(not self.steam_busy)
        self.replace_btn.setEnabled(not self.steam_busy)

    # ------------------------------------------------------------ workers

    def start(self) -> None:
        if not self.settings["api_key"]:
            QMessageBox.warning(self, TITLE, "Set the SteamGridDB API key in Settings first.")
            return
        self.go = True
        self._dispatch()

    def pause(self) -> None:
        self.go = False                 # the titles being worked on finish their step
        self._update_buttons()

    def retry_failed(self) -> None:
        for j in self.jobs:
            if j.state in (core.FAILED, core.NOT_FOUND):
                self._requeue(j)
        self._dispatch()

    def _requeue(self, j: Job, first: bool = False) -> None:
        j.state, j.phase, j.cancelled = core.QUEUED, "fetch", False
        j.say("Queued again")
        if j in self.todo:
            self.todo.remove(j)
        self.todo.appendleft(j) if first else self.todo.append(j)
        self._paint(j)

    def _dispatch(self) -> None:
        """Start workers while there are free ones. Titles going on after a choice (phase
        not "fetch") run first, and even when paused."""
        while len(self.running) < self.settings["workers"] and self.todo:
            nxt = next((j for j in self.todo if j.phase != "fetch"), None)
            if nxt is None:
                if not self.go:
                    break
                nxt = self.todo[0]
            self.todo.remove(nxt)
            self._run(nxt)
        if self.go and not self.todo and not self.running:
            self.go = False
        self._update_buttons()

    def _run(self, j: Job) -> None:
        self.running.add(id(j))
        j.state = core.WORKING
        self._paint(j)
        s = dict(self.settings)

        def changed():
            self.bus.changed.emit(j)

        def work():
            try:
                if j.phase == "fetch":
                    core.fetch(j, s, changed)
                if j.state == core.WORKING and j.phase == "icon":
                    core.find_icon(j, changed)
                if j.state == core.WORKING and j.phase == "write":
                    core.finish(j)
            except core.Cancelled:
                j.state = core.SKIPPED
                j.say("Skipped")
            except Exception as e:
                j.state = core.FAILED
                j.say(f"Failed: {e}")
            self.bus.ended.emit(j)
        threading.Thread(target=work, daemon=True).start()

    def _job_changed(self, j: Job | None) -> None:
        if j is None:                   # the folder icons are all done
            self.a_icons.setEnabled(True)
            return
        self._paint(j)
        if self._selected() is j:
            self._show_selected()

    def _job_ended(self, j: Job) -> None:
        self.running.discard(id(j))
        self._paint(j)
        if self._selected() is j:
            self._show_selected()
        elif j.state in core.WAITING_FOR_USER and self._selected() is None:
            self._select(j)
        self._dispatch()

    # ------------------------------------------------------------ the selected title

    def _selected(self) -> Job | None:
        rows = {i.row() for i in self.table.selectedIndexes()}
        if len(rows) != 1:
            return None
        r = rows.pop()
        return next((j for j in self.jobs if self.rows[id(j)] == r), None)

    def _selected_all(self) -> list[Job]:
        rows = {i.row() for i in self.table.selectedIndexes()}
        return [j for j in self.jobs if self.rows[id(j)] in rows]

    def _select(self, j: Job) -> None:
        self.table.selectRow(self.rows[id(j)])
        self.table.scrollToItem(self.table.item(self.rows[id(j)], 0))

    def _show_selected(self) -> None:
        j = self._selected()
        if j is None:
            self.d_title.setText("—" if not self._selected_all() else f"{len(self._selected_all())} titles selected")
            self.d_folder.setText("")
            self.d_cover.clear(); self.d_facts.setText("")
            self.choice.setCurrentIndex(0)
            self.d_log.setPlainText("")
            return
        self.d_title.setText(j.title)
        self.d_folder.setText(str(j.folder))
        cover = j.assets.get("cover")
        pm = QPixmap(str(cover)) if cover else QPixmap()
        if pm.isNull():
            self.d_cover.setText("no cover")
        else:
            self.d_cover.setPixmap(pm.scaled(self.d_cover.size(), Qt.AspectRatioMode.KeepAspectRatio,
                                             Qt.TransformationMode.SmoothTransformation))
        facts = [f"<b style='color:{COLORS.get(j.state)}'>{j.state}</b>"]
        if j.state not in (core.QUEUED,):
            facts.append(f"VR: {'yes' if j.vr else 'no'}")
            facts.append("Artwork: " + (", ".join(k for k in core.ASSETS if j.assets.get(k)) or "none"))
            if j.exe:
                try:
                    facts.append(f"Exe: {Path(j.exe).relative_to(j.folder)}")
                except ValueError:
                    facts.append(f"Exe: {j.exe}")
        if j.search_term:
            facts.append(f"Searched as: “{j.search_term}”")
        self.d_facts.setText("<br>".join(facts))
        self.d_log.setPlainText("\n".join(j.log))
        self.d_log.verticalScrollBar().setValue(self.d_log.verticalScrollBar().maximum())
        if j.state == core.NEED_EXE:
            if self.choice.currentIndex() != 1 or self.exe_list.property("job") != id(j):
                self.exe_list.clear()
                for p in j.exes:
                    try:
                        size = p.stat().st_size / 1e6
                    except OSError:
                        size = 0
                    it = QListWidgetItem(QIcon.fromTheme("application-x-ms-dos-executable"),
                                         f"{p.relative_to(j.folder)}    ({size:.1f} MB)")
                    it.setData(Qt.ItemDataRole.UserRole, str(p))
                    self.exe_list.addItem(it)
                self.exe_list.setCurrentRow(0)
                self.exe_list.setProperty("job", id(j))
            self.choice.setCurrentIndex(1)
        elif j.state == core.NEED_ICON:
            if self.choice.currentIndex() != 2 or self.icon_list.property("job") != id(j):
                self.icon_list.clear()
                for p in j.icons:
                    pm = QPixmap(str(p))
                    try:
                        label = str(p.relative_to(j.folder))
                    except ValueError:
                        label = p.name
                    it = QListWidgetItem(QIcon(pm) if not pm.isNull() else QIcon.fromTheme("image-x-generic"), label)
                    it.setToolTip(str(p))
                    it.setData(Qt.ItemDataRole.UserRole, str(p))
                    self.icon_list.addItem(it)
                self.icon_list.setCurrentRow(0)
                self.icon_list.setProperty("job", id(j))
            self.choice.setCurrentIndex(2)
        else:
            self.choice.setCurrentIndex(0)

    def _choose_exe(self, none: bool = False) -> None:
        j = self._selected()
        if j is None or j.state != core.NEED_EXE:
            return
        it = self.exe_list.currentItem()
        if not none and it is None:
            return
        j.exe = None if none else Path(it.data(Qt.ItemDataRole.UserRole))
        j.say("No exe" if none else f"Exe: {j.exe.relative_to(j.folder)}")
        j.phase = "icon"
        self._go_on(j)

    def _choose_icon(self, none: bool = False) -> None:
        j = self._selected()
        if j is None or j.state != core.NEED_ICON:
            return
        it = self.icon_list.currentItem()
        if not none and it is None:
            return
        self._set_icon(j, None if none else Path(it.data(Qt.ItemDataRole.UserRole)))

    def _choose_icon_file(self) -> None:
        j = self._selected()
        if j is None or j.state != core.NEED_ICON:
            return
        f, _ = QFileDialog.getOpenFileName(self, "Icon", str(j.folder), "Images (*.png *.jpg *.jpeg *.ico *.bmp *.webp)")
        if f:
            self._set_icon(j, Path(f))

    def _set_icon(self, j: Job, src: Path | None) -> None:
        if src is not None:
            try:
                j.assets["icon"] = core.set_icon_from(src, j.folder / core.COVERS)
                j.say(f"Icon: {src.name}")
            except OSError as e:
                QMessageBox.warning(self, TITLE, f"Could not copy it: {e}")
                return
        else:
            j.say("No icon")
        j.phase = "write"
        self._go_on(j)

    def _go_on(self, j: Job) -> None:
        j.state = core.QUEUED
        self.todo.appendleft(j)
        self._paint(j)
        self._dispatch()
        self._next_waiting(after=j)

    def _next_waiting(self, after: Job | None = None) -> None:
        waiting = [j for j in self.jobs if j.state in core.WAITING_FOR_USER]
        if not waiting:
            if after is not None:
                self._show_selected()
            return
        cur = after or self._selected()
        start = self.jobs.index(cur) + 1 if cur in self.jobs else 0
        nxt = next((j for j in self.jobs[start:] + self.jobs[:start] if j.state in core.WAITING_FOR_USER), None)
        if nxt:
            self._select(nxt)

    def _menu(self, pos) -> None:
        jobs = self._selected_all()
        if not jobs:
            return
        m = QMenu(self)
        again = m.addAction(QIcon.fromTheme("edit-redo"), "Process again")
        search = m.addAction(QIcon.fromTheme("edit-find"), "Search with another name…") if len(jobs) == 1 else None
        skip = m.addAction(QIcon.fromTheme("process-stop"), "Skip")
        m.addSeparator()
        open_ = m.addAction(QIcon.fromTheme("system-file-manager"), "Open folder") if len(jobs) == 1 else None
        a = m.exec(self.table.viewport().mapToGlobal(pos))
        if a is None:
            return
        if a is open_:
            if core.IS_LINUX:
                subprocess.Popen(["xdg-open", str(jobs[0].folder)], start_new_session=True,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            else:
                os.startfile(jobs[0].folder)
            return
        for j in jobs:
            if a is skip:
                if id(j) in self.running:
                    j.cancelled = True          # its worker stops at the next step
                    j.say("Skipping after this step…")
                else:
                    if j in self.todo:
                        self.todo.remove(j)
                    j.state = core.SKIPPED
                    j.say("Skipped")
                self._paint(j)
            elif a is again and id(j) not in self.running:
                j.assets, j.exes, j.icons, j.exe = {}, [], [], None
                self._requeue(j, first=True)
            elif a is search and id(j) not in self.running:
                term, ok = QInputDialog.getText(self, TITLE, "Search SteamGridDB for:", text=j.search_term or j.folder.name)
                if ok and term.strip():
                    j.search_term = term.strip()
                    j.name, j.assets, j.exes, j.icons, j.exe = "", {}, [], [], None
                    self._requeue(j, first=True)
        self._dispatch()
        self._show_selected()

    def folder_icons(self) -> None:
        """Done titles (selected ones, or all): their icon becomes their folder's icon."""
        jobs = [j for j in (self._selected_all() or self.jobs) if j.state in (core.DONE, core.ALREADY)]
        if not jobs:
            return
        self.a_icons.setEnabled(False)

        def work():
            for j in jobs:
                j.say(core.folder_icon(j.folder, j.assets.get("icon")))
                self.bus.changed.emit(j)
            self.bus.changed.emit(None)
        threading.Thread(target=work, daemon=True).start()

    # ------------------------------------------------------------ settings

    def open_settings(self) -> None:
        d = SettingsDialog(self, self.settings)
        if d.exec() != QDialog.DialogCode.Accepted:
            return
        old = self.settings
        self.settings = d.result_settings()
        core.save_settings(self.settings)
        if self.settings["libraries"] != old["libraries"] or self.settings["root"] != old["root"]:
            self.rescan()
        else:
            self._dispatch()

    # ------------------------------------------------------------ into Steam

    def to_steam(self, replace: bool) -> None:
        if self.steam_busy:
            return
        if replace:
            q = ("Replace rewrites Steam's non-Steam shortcuts and every file in its grid folder (custom artwork "
                 "of your Steam games too) from the games' custom_info.json.\n\nGo on?")
            if QMessageBox.question(self, TITLE, q) != QMessageBox.StandardButton.Yes:
                return
        restart = False
        if core.steam_running():
            q = ("Steam is running: it has to be closed while its shortcuts are written, or it overwrites them.\n\n"
                 "Close Steam now and start it again afterwards?")
            if QMessageBox.question(self, TITLE, q) != QMessageBox.StandardButton.Yes:
                return
            restart = True
        self.steam_busy = True
        self._update_buttons()
        self.log.clear()
        s = dict(self.settings)
        say = self.bus.steam_log.emit

        def work():
            try:
                if restart:
                    say("Closing Steam… (don't start it again until this is done)")
                    if not core.stop_steam(say=say):
                        self.bus.steam_done.emit("Steam did not close: nothing was written.")
                        return
                added, copied = (core.replace if replace else core.add_missing)(s, say)
                msg = f"Done: {added} shortcut(s), {copied} artwork file(s)."
            except Exception as e:
                msg = f"Failed: {e}"
            if restart:
                say("Starting Steam again…")
                try:
                    core.start_steam()
                except Exception as e:
                    say(f"Could not start Steam: {e}")
            self.bus.steam_done.emit(msg)
        threading.Thread(target=work, daemon=True).start()

    def _steam_done(self, msg: str) -> None:
        self.log.appendPlainText(msg)
        self.steam_busy = False
        self._update_buttons()

    def closeEvent(self, ev) -> None:
        if self.running or self.steam_busy:
            if QMessageBox.question(self, TITLE, "Titles are still being worked on. Close anyway?") \
                    != QMessageBox.StandardButton.Yes:
                ev.ignore()
                return
            for j in self.jobs:
                j.cancelled = True
        super().closeEvent(ev)


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("steam-automation")
    app.setDesktopFileName("steam-automation")
    w = Window()
    w.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
