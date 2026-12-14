#!/usr/bin/env python3
"""SPEEDY backup: the window shown when the SPEEDY SSD gets mounted (CyanManager's "SPEEDY
mounted" function, fired by trigger.py next to it).

Left: the folders and files of this PC to back up, each with whether it can be read now (a
drive not mounted: red). Right: SPEEDY (mounted, free space, snapshots) and, per path, what
a backup would do: files to add, to overwrite (they differ), to remove (gone from the PC).
"Back up…" asks once per path before overwriting or removing; adding is not asked.
The copying and the rest are in speedy_backup.py.

Run it with a Python that has PySide6 (CyanManager's .venv does).
CyanManager waits for this window to close before it polls the trigger again.
It opens centred on the screen the mouse is on, on every virtual desktop (through
CyanManager's KWin bridge, as the phone window does).
"""
from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QDialog, QDialogButtonBox, QFileDialog,
                               QFrame, QGridLayout, QHBoxLayout, QHeaderView, QLabel, QListWidget, QListWidgetItem,
                               QMessageBox, QProgressBar, QPushButton, QSplitter, QTabWidget, QTreeWidget, QTreeWidgetItem,
                               QVBoxLayout, QWidget)

sys.path.insert(0, str(Path(__file__).resolve().parent))
import speedy_backup as sb          # noqa: E402
from speedy_backup import Avail, Plan   # noqa: E402

POLL_MS = 3000                      # how often it looks whether the paths and SPEEDY are still there
GREEN, RED, AMBER, GREY = "#3c9", "#e55", "#e9a23b", "#888"
TITLE = "SPEEDY backup"
BITWARDEN = "Bitwarden vault"       # its Outcome's path: copied at each backup (speedy_backup.bitwarden_backup)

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


def pct(p: float) -> str:
    return f"{p:.0f}%" if p >= 1 or p == 0 else f"{p:.1f}%" if p >= 0.1 else "<0.1%"


def dot(color: str) -> QIcon:
    pm = QPixmap(14, 14)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setBrush(QColor(color)); p.setPen(Qt.PenStyle.NoPen)
    p.drawEllipse(2, 2, 10, 10)
    p.end()
    return QIcon(pm)


class Bus(QObject):
    checked = Signal(int, object, object, bool, bool)   # generation, {path: Avail}, {path: Plan}, SPEEDY mounted, all done
    polled = Signal(object, bool)                 # {path: Avail}, SPEEDY mounted
    progress = Signal(int, int, str)              # bytes done, bytes in all, what
    finished = Signal(object, str)                # [Outcome], snapshot text
    prepared = Signal(bool, str)
    unmounted = Signal(bool, str)


KINDS = {"new": ("New", GREEN, "Copied to SPEEDY: not there yet."),
         "overwrite": ("Overwrite", AMBER, "On SPEEDY already, but the PC's file differs (size or modification time): "
                                           "SPEEDY's copy is replaced."),
         "remove": ("Remove", RED, "On SPEEDY, gone from the PC: removed from SPEEDY if you allow it.")}


def _when(p: Path) -> tuple[str, float]:
    try:
        t = p.stat().st_mtime
    except OSError:
        return "", 0.0
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(t)), t


class SortItem(QTreeWidgetItem):
    """Sorted by the number kept in UserRole (sizes, times), else by the text; folders first."""

    def __lt__(self, other: QTreeWidgetItem) -> bool:
        c = self.treeWidget().sortColumn() if self.treeWidget() else 0
        a, b = self.data(c, Qt.ItemDataRole.UserRole), other.data(c, Qt.ItemDataRole.UserRole)
        fa, fb = self.childCount() > 0, other.childCount() > 0
        if c == 0 and fa != fb:
            return fa
        if a is not None and b is not None:
            return a < b
        return self.text(c).lower() < other.text(c).lower()


class FilesDialog(QDialog):
    """The files a backup of one path would add, overwrite or remove, folder by folder."""

    def __init__(self, parent: QWidget, pl: Plan, which: str = "") -> None:
        super().__init__(parent)
        self.setWindowTitle(f"{pl.path}: what a backup changes")
        self.resize(820, 560)
        lay = QVBoxLayout(self)
        head = QLabel(f"<b>{pl.path}</b>")
        lay.addWidget(head)
        tabs = QTabWidget()
        for kind, (title, color, explain) in KINDS.items():
            files = pl.items.get(kind, [])
            if not files:
                continue
            page = QWidget()
            pv = QVBoxLayout(page)
            note = QLabel(explain); note.setStyleSheet(f"color: {GREY}")
            pv.addWidget(note)
            pv.addWidget(self._tree(pl, kind, files))
            tabs.addTab(page, f"{title} ({len(files):,})")
            if kind == which:
                tabs.setCurrentWidget(page)
        if not tabs.count():
            lay.addWidget(QLabel("Nothing to change: SPEEDY's copy is up to date."))
        lay.addWidget(tabs, 1)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _tree(self, pl: Plan, kind: str, files: list[tuple[str, int]]) -> QTreeWidget:
        over = kind == "overwrite"
        tree = QTreeWidget()
        cols = ["Name", "Files", "Size"] + (["Modified on PC", "Modified on SPEEDY"] if over else [])
        tree.setHeaderLabels(cols)
        hv = tree.header()
        hv.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for c in range(1, len(cols)):
            hv.setSectionResizeMode(c, QHeaderView.ResizeMode.ResizeToContents)
        folders: dict[str, QTreeWidgetItem] = {}
        totals: dict[str, list[int]] = {}       # folder: [files, bytes]

        def folder(path: str) -> QTreeWidgetItem | None:
            if not path:
                return None
            if path not in folders:
                up, _, name = path.rpartition("/")
                it = SortItem([name + "/"])
                parent = folder(up)
                (parent.addChild(it) if parent else tree.addTopLevelItem(it))
                folders[path] = it
                totals[path] = [0, 0]
            return folders[path]

        for name, size in files:
            pc, sp = sb.file_paths(pl, name)
            if kind == "remove":
                try:
                    size = sp.stat().st_size
                except OSError:
                    pass
            up, _, base = name.rpartition("/")
            it = SortItem([base, "", human(size)])
            it.setData(2, Qt.ItemDataRole.UserRole, size)
            it.setToolTip(0, name)
            if over:
                (a, ta), (b, tb) = _when(pc), _when(sp)
                it.setText(3, a); it.setData(3, Qt.ItemDataRole.UserRole, ta)
                it.setText(4, b); it.setData(4, Qt.ItemDataRole.UserRole, tb)
                if tb > ta:                       # SPEEDY's copy is the newer one: worth a look
                    it.setForeground(4, QBrush(QColor(RED)))
                    it.setToolTip(4, "SPEEDY's copy is newer than the PC's")
            parent = folder(up)
            (parent.addChild(it) if parent else tree.addTopLevelItem(it))
            while up:
                totals[up][0] += 1; totals[up][1] += size
                up = up.rpartition("/")[0]
        for path, it in folders.items():
            n, b = totals[path]
            it.setText(1, f"{n:,}"); it.setData(1, Qt.ItemDataRole.UserRole, n)
            it.setText(2, human(b)); it.setData(2, Qt.ItemDataRole.UserRole, b)
            f = it.font(0); f.setBold(True); it.setFont(0, f)
        for c in range(1, len(cols)):
            for it in folders.values():
                it.setTextAlignment(c, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        tree.setSortingEnabled(True)
        tree.sortByColumn(0, Qt.SortOrder.AscendingOrder)
        if len(files) <= 200:
            tree.expandAll()
        elif tree.topLevelItemCount() == 1:
            tree.topLevelItem(0).setExpanded(True)
        return tree


class ConfirmDialog(QDialog):
    """Once per path: may it overwrite the files that differ, remove the files gone from the PC?"""

    def __init__(self, parent: QWidget, plans: list[Plan]) -> None:
        super().__init__(parent)
        self.setWindowTitle("Overwrite and remove on SPEEDY?")
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("New files are copied in any case. For each folder, choose whether SPEEDY's copies\n"
                             "may be overwritten (the file on the PC differs) or removed (gone from the PC)."))
        grid = QGridLayout()
        self.boxes: dict[str, tuple[QCheckBox | None, QCheckBox | None]] = {}
        row = 0
        for pl in plans:
            if not (pl.overwrite or pl.remove):
                continue
            name = QLabel(f"<b>{pl.path}</b>")
            grid.addWidget(name, row, 0)
            show = QPushButton("Show files…")
            show.clicked.connect(lambda _=False, pl=pl: FilesDialog(self, pl, "overwrite" if pl.overwrite else "remove").exec())
            grid.addWidget(show, row, 1, Qt.AlignmentFlag.AlignRight)
            row += 1
            ow = rm = None
            if pl.overwrite:
                ow = QCheckBox(f"Overwrite {pl.overwrite:,} file{'s' if pl.overwrite != 1 else ''} "
                               f"({pct(pl.overwrite_pct)} of {pl.files:,}, {human(pl.overwrite_bytes)})")
                ow.setChecked(True)
                grid.addWidget(ow, row, 0)
            if pl.remove:
                rm = QCheckBox(f"Remove {pl.remove:,} file{'s' if pl.remove != 1 else ''} from SPEEDY "
                               f"({pct(pl.remove_pct)} of its copy)")
                rm.setStyleSheet(f"color: {RED if pl.remove_pct >= 10 else ''}")
                rm.setChecked(pl.remove_pct < 10)       # removing a big share: only if ticked on purpose
                grid.addWidget(rm, row, 1)
            self.boxes[pl.path] = (ow, rm)
            row += 1
        lay.addLayout(grid)
        note = QLabel("A read-only snapshot is kept after the backup: what is overwritten or removed\n"
                      "can still be found in the snapshots before it.")
        note.setStyleSheet(f"color: {GREY}")
        lay.addWidget(note)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        go = bb.addButton("Back up", QDialogButtonBox.ButtonRole.AcceptRole)
        go.setDefault(True)
        bb.accepted.connect(self.accept); bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def answers(self) -> dict[str, tuple[bool, bool]]:
        return {p: (bool(ow and ow.isChecked()), bool(rm and rm.isChecked())) for p, (ow, rm) in self.boxes.items()}


class SpeedyWindow(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(TITLE)
        self.resize(1050, 560)
        self.cfg = sb.load_config()
        self.avail: dict[str, Avail] = {}
        self.plans: dict[str, Plan] = {}
        self.mounted = False
        self.gen = 0                    # which check the results belong to
        self.checking = False
        self.busy = False               # a backup or the preparation runs
        self._cancel = False
        self._result = ""               # how the last backup or preparation went: stays shown
        self.bus = Bus()
        self.bus.checked.connect(self._checked)
        self.bus.polled.connect(self._polled)
        self.bus.progress.connect(self._progress)
        self.bus.finished.connect(self._finished)
        self.bus.prepared.connect(self._prepared)
        self.bus.unmounted.connect(self._unmounted)

        # ---- left: what to back up
        left = QWidget()
        ll = QVBoxLayout(left); ll.setContentsMargins(0, 0, 0, 0)
        h = QLabel("To back up"); f = QFont(); f.setBold(True); f.setPointSize(12); h.setFont(f)
        ll.addWidget(h)
        self.list = QListWidget()
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.list.setAlternatingRowColors(True)
        self.list.itemSelectionChanged.connect(self._selection)
        self.list.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        ll.addWidget(self.list, 1)
        lb = QHBoxLayout()
        self.add_dir_btn = QPushButton("Add folder…"); self.add_dir_btn.clicked.connect(self.add_folder)
        self.add_file_btn = QPushButton("Add files…"); self.add_file_btn.clicked.connect(self.add_files)
        self.remove_btn = QPushButton("Remove"); self.remove_btn.clicked.connect(self.remove_selected)
        self.remove_btn.setEnabled(False)
        lb.addWidget(self.add_dir_btn); lb.addWidget(self.add_file_btn); lb.addStretch(1); lb.addWidget(self.remove_btn)
        ll.addLayout(lb)

        # ---- right: SPEEDY and the plan
        right = QWidget()
        rl = QVBoxLayout(right); rl.setContentsMargins(0, 0, 0, 0)
        head = QHBoxLayout()
        t = QLabel("SPEEDY"); t.setFont(f)
        self.state = QLabel()
        head.addWidget(t); head.addSpacing(10); head.addWidget(self.state, 1)
        self.open_btn = QPushButton("Open SPEEDY")
        self.open_btn.clicked.connect(lambda: self._open(sb.BACKUP / sb.OS_KEY if sb.prepared() else sb.ROOT))
        self.prepare_btn = QPushButton("Prepare SPEEDY…")
        self.prepare_btn.setToolTip("Makes backup/ (a btrfs subvolume) and snapshots/ on SPEEDY, yours.\n"
                                    "Once, as root: touch the key.")
        self.prepare_btn.clicked.connect(self.prepare)
        self.unmount_btn = QPushButton("Unmount")
        self.unmount_btn.setToolTip("Unmounts SPEEDY and powers it off: then it can be unplugged")
        self.unmount_btn.clicked.connect(self.unmount)
        head.addWidget(self.prepare_btn); head.addWidget(self.open_btn); head.addWidget(self.unmount_btn)
        rl.addLayout(head)
        self.speedy_info = QLabel(); self.speedy_info.setStyleSheet(f"color: {GREY}")
        rl.addWidget(self.speedy_info)

        self.table = QTreeWidget()
        self.table.setRootIsDecorated(False)
        self.table.setHeaderLabels(["Path", "Files", "Size", "New", "Overwrite", "Remove"])
        hv = self.table.header()
        hv.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for c in range(1, 6):
            hv.setSectionResizeMode(c, QHeaderView.ResizeMode.ResizeToContents)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.table.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.table.itemClicked.connect(self._table_clicked)
        self.table.itemDoubleClicked.connect(lambda it, c: self._show_files(it.text(0), ""))
        rl.addWidget(self.table, 1)

        self.summary = QLabel(); self.summary.setWordWrap(True)
        rl.addWidget(self.summary)
        self.bar = QProgressBar(); self.bar.hide()
        rl.addWidget(self.bar)
        self.status = QLabel(); self.status.setWordWrap(True)
        rl.addWidget(self.status)
        self.last = QLabel(); self.last.setStyleSheet(f"color: {GREY}")
        rl.addWidget(self.last)
        rb = QHBoxLayout()
        self.check_btn = QPushButton("Check again"); self.check_btn.clicked.connect(self.check)
        self.cancel_btn = QPushButton("Cancel"); self.cancel_btn.clicked.connect(self.cancel); self.cancel_btn.hide()
        self.backup_btn = QPushButton("Back up…"); self.backup_btn.clicked.connect(self.start_backup)
        self.backup_btn.setDefault(True)
        close_btn = QPushButton("Close"); close_btn.clicked.connect(self.close)
        rb.addWidget(self.check_btn); rb.addStretch(1); rb.addWidget(self.cancel_btn); rb.addWidget(self.backup_btn)
        rb.addWidget(close_btn)
        rl.addLayout(rb)

        split = QSplitter()
        split.addWidget(left); split.addWidget(right)
        split.setStretchFactor(0, 2); split.setStretchFactor(1, 3)
        split.setHandleWidth(10)
        lay = QVBoxLayout(self)
        lay.addWidget(split)

        self._show_last()
        self._fill_list()
        self.check()
        self.timer = QTimer(self, interval=POLL_MS, timeout=self.poll)
        self.timer.start()

    # ---------------------------------------------------------- the list

    def _paths(self) -> list[str]:
        return sb.entries(self.cfg)

    def _fill_list(self) -> None:
        sel = {i.data(Qt.ItemDataRole.UserRole) for i in self.list.selectedItems()}
        self.list.clear()
        for p in self._paths():
            a = self.avail.get(p)
            it = QListWidgetItem()
            it.setData(Qt.ItemDataRole.UserRole, p)
            if a is None:
                it.setIcon(dot(GREY)); sub = "checking…"
            elif not a.ok:
                it.setIcon(dot(RED)); sub = a.why
            else:
                pl = self.plans.get(p)
                kind = "folder" if a.kind == "dir" else "file"
                if pl and not pl.error:
                    sub = f"{kind} · {pl.files:,} file{'s' if pl.files != 1 else ''} · {human(pl.size)}"
                    it.setIcon(dot(AMBER if pl.changes else GREEN))
                    sub += f" · {pl.changes:,} change{'s' if pl.changes != 1 else ''}" if pl.changes else " · up to date"
                else:
                    it.setIcon(dot(GREEN if not pl else AMBER))
                    sub = kind + (f" · {pl.error}" if pl else "")
            it.setText(f"{p}\n{sub}")
            it.setToolTip(p)
            self.list.addItem(it)
            it.setSelected(p in sel)

    def _selection(self) -> None:
        self.remove_btn.setEnabled(bool(self.list.selectedItems()) and not self.busy)

    def add_folder(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "A folder to back up", str(Path.home()))
        if d:
            self._add([d])

    def add_files(self) -> None:
        fs, _ = QFileDialog.getOpenFileNames(self, "Files to back up", str(Path.home()))
        if fs:
            self._add(fs)

    def _add(self, paths: list[str]) -> None:
        new = [os.path.abspath(p) for p in paths]
        bad = [p for p in new if p == str(sb.ROOT) or p.startswith(str(sb.ROOT) + "/")]
        if bad:
            QMessageBox.warning(self, TITLE, "That is on SPEEDY itself.")
            return
        sb.set_entries(self.cfg, self._paths() + new)
        sb.save_config(self.cfg)
        self.check()

    def remove_selected(self) -> None:
        gone = {i.data(Qt.ItemDataRole.UserRole) for i in self.list.selectedItems()}
        sb.set_entries(self.cfg, [p for p in self._paths() if p not in gone])
        sb.save_config(self.cfg)
        for p in gone:
            self.avail.pop(p, None); self.plans.pop(p, None)
        self._fill_list(); self._fill_table()

    # ---------------------------------------------------------- checking

    def check(self) -> None:
        """Availability of each path, and (SPEEDY mounted) the dry run of each one available."""
        if self.busy:
            return
        self.gen += 1
        gen, paths = self.gen, self._paths()
        self.checking = True
        self._update_buttons()
        self.status.setText(self._result or ("Checking what a backup would do…" if paths else ""))

        def work():
            mounted = sb.speedy_mounted()
            avail = {p: sb.availability_timed(p) for p in paths}
            plans = {}
            if mounted:
                for p in paths:
                    if avail[p].ok:
                        plans[p] = sb.plan(p, avail[p].kind)
                        self.bus.checked.emit(gen, dict(avail), dict(plans), True, False)   # one more path done
            self.bus.checked.emit(gen, avail, plans, mounted, True)
        threading.Thread(target=work, daemon=True).start()

    def _checked(self, gen: int, avail: dict, plans: dict, mounted: bool, final: bool) -> None:
        if gen != self.gen:
            return
        self.avail, self.plans = avail, plans
        self.mounted = mounted
        if final:
            self.checking = False
            self.status.setText(self._result)
        self._fill_list(); self._fill_table(); self._show_speedy(); self._update_buttons()

    def poll(self) -> None:
        """Every few seconds: a path or SPEEDY that came or went: check again."""
        if self.busy or self.checking:
            return
        paths = self._paths()

        def work():
            self.bus.polled.emit({p: sb.availability_timed(p, 2.0) for p in paths}, sb.speedy_mounted())
        threading.Thread(target=work, daemon=True).start()

    def _polled(self, avail: dict, mounted: bool) -> None:
        if self.busy or self.checking:
            return
        before = {p: (a.ok, a.why) for p, a in self.avail.items()}
        if mounted != self.mounted or {p: (a.ok, a.why) for p, a in avail.items()} != before:
            self.check()
        else:
            self._show_speedy()

    # ---------------------------------------------------------- the right side

    def _fill_table(self) -> None:
        self.table.clear()
        tot = Plan("", "")
        for p in self._paths():
            a, pl = self.avail.get(p), self.plans.get(p)
            row = QTreeWidgetItem([p, "", "", "", "", ""])
            row.setToolTip(0, p)
            if a is not None and not a.ok:
                row.setText(1, a.why)
                row.setForeground(1, QBrush(QColor(RED)))
                row.setFirstColumnSpanned(False)
            elif pl is None:
                row.setText(1, "—" if not self.mounted else "…")
            elif pl.error and not pl.files:
                row.setText(1, pl.error); row.setForeground(1, QBrush(QColor(RED)))
            else:
                row.setText(1, f"{pl.files:,}"); row.setText(2, human(pl.size))
                row.setText(3, f"{pl.new:,}" if pl.new else "")
                row.setText(4, f"{pl.overwrite:,} ({pct(pl.overwrite_pct)})" if pl.overwrite else "")
                row.setText(5, f"{pl.remove:,} ({pct(pl.remove_pct)})" if pl.remove else "")
                for c, n in ((3, pl.new), (4, pl.overwrite), (5, pl.remove)):
                    if n:
                        f = row.font(c); f.setUnderline(True); row.setFont(c, f)
                        row.setToolTip(c, "Click: the files, folder by folder")
                row.setForeground(3, QBrush(QColor(GREEN)))
                row.setForeground(4, QBrush(QColor(AMBER)))
                row.setForeground(5, QBrush(QColor(RED)))
                for k in ("files", "size", "new", "new_bytes", "overwrite", "overwrite_bytes", "remove"):
                    setattr(tot, k, getattr(tot, k) + getattr(pl, k))
            for c in range(1, 6):
                row.setTextAlignment(c, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.table.addTopLevelItem(row)
        if not self._paths():
            self.summary.setText("Nothing chosen yet: add folders or files on the left.")
        elif not self.mounted:
            self.summary.setText("")
        elif not self.plans:
            self.summary.setText("")
        elif not tot.changes:
            self.summary.setText(f"<span style='color:{GREEN}'>Up to date</span>: {tot.files:,} files, "
                                 f"{human(tot.size)} on SPEEDY as on the PC.")
        else:
            parts = []
            if tot.new:
                parts.append(f"<span style='color:{GREEN}'>{tot.new:,} new</span> ({human(tot.new_bytes)})")
            if tot.overwrite:
                parts.append(f"<span style='color:{AMBER}'>{tot.overwrite:,} to overwrite</span> "
                             f"({pct(tot.overwrite_pct)} of {tot.files:,}, {human(tot.overwrite_bytes)})")
            if tot.remove:
                parts.append(f"<span style='color:{RED}'>{tot.remove:,} to remove</span>")
            self.summary.setText(f"<b>{tot.changes:,} changes</b>: " + ", ".join(parts)
                                 + f" — to copy: {human(tot.new_bytes + tot.overwrite_bytes)}")

    def _table_clicked(self, it: QTreeWidgetItem, col: int) -> None:
        if col in (3, 4, 5) and it.text(col):
            self._show_files(it.text(0), {3: "new", 4: "overwrite", 5: "remove"}[col])

    def _show_files(self, path: str, which: str) -> None:
        pl = self.plans.get(path)
        if pl is not None and not (pl.error and not pl.files):
            FilesDialog(self, pl, which).exec()

    def _show_speedy(self) -> None:
        if not self.mounted:
            self.state.setText(f"<span style='color:{RED}'>● not mounted</span>")
            self.speedy_info.setText(f"Plug in SPEEDY: it mounts at {sb.ROOT} by itself.")
        else:
            sp = sb.space()
            free = f"{human(sp[0])} free of {human(sp[1])}" if sp else ""
            if sb.prepared():
                snaps = sb.snapshots()
                self.state.setText(f"<span style='color:{GREEN}'>● mounted</span>  {free}")
                bw = _when(sb.BW_DEST / "data.json")[0]
                self.speedy_info.setText(f"{len(snaps)} snapshot{'s' if len(snaps) != 1 else ''}"
                                         + (f", latest {snaps[-1]}" if snaps else "")
                                         + f" · mirror in {sb.BACKUP / sb.OS_KEY}"
                                         + f" · Bitwarden vault: {bw or 'not copied yet'}")
            else:
                self.state.setText(f"<span style='color:{AMBER}'>● mounted, not prepared</span>  {free}")
                self.speedy_info.setText("Prepare SPEEDY once (a backup folder and its snapshots, yours) "
                                         "before the first backup.")
        self._update_buttons()

    def _show_last(self) -> None:
        last = self.cfg["last"].get(sb.OS_KEY)
        if last:
            self.last.setText(f"Last backup {time.strftime('%Y-%m-%d %H:%M', time.localtime(last['at']))}: "
                              f"{last['text']}")

    def _update_buttons(self) -> None:
        ready = self.mounted and sb.prepared()
        changes = any(pl.changes for pl in self.plans.values())
        self.prepare_btn.setVisible(self.mounted and not sb.prepared())
        self.prepare_btn.setEnabled(not self.busy)
        self.open_btn.setEnabled(self.mounted)
        self.unmount_btn.setEnabled(self.mounted and not self.busy and not self.checking)
        self.backup_btn.setEnabled(ready and not self.busy and not self.checking)   # Bitwarden: every time
        self.backup_btn.setToolTip("" if changes else "No file changed: copies the Bitwarden vault and takes a snapshot")
        self.check_btn.setEnabled(not self.busy and not self.checking)
        for b in (self.add_dir_btn, self.add_file_btn):
            b.setEnabled(not self.busy)
        self.remove_btn.setEnabled(bool(self.list.selectedItems()) and not self.busy)

    def _open(self, path: Path) -> None:
        subprocess.Popen(["xdg-open", str(path)], start_new_session=True,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    # ---------------------------------------------------------- prepare

    def prepare(self) -> None:
        self.busy = True
        self._update_buttons()
        self.status.setText("Preparing SPEEDY: touch the key…")
        threading.Thread(target=lambda: self.bus.prepared.emit(*sb.prepare()), daemon=True).start()

    def _prepared(self, ok: bool, said: str) -> None:
        self.busy = False
        self._result = "SPEEDY is ready." if ok else f"<span style='color:{RED}'>Not prepared: {said}</span>"
        self._show_speedy()
        self.check()

    # ---------------------------------------------------------- unmount

    def unmount(self) -> None:
        if self.busy:
            return
        self.busy = True
        self._update_buttons()
        self.status.setText("Unmounting SPEEDY…")
        threading.Thread(target=lambda: self.bus.unmounted.emit(*sb.unmount()), daemon=True).start()

    def _unmounted(self, ok: bool, said: str) -> None:
        self.busy = False
        self._result = said if ok else f"<span style='color:{RED}'>Not unmounted: {said}</span>"
        self.status.setText(self._result)
        self.check()

    # ---------------------------------------------------------- backup

    def start_backup(self) -> None:
        if self.busy:
            return
        if not (self.mounted and sb.prepared()):
            return
        todo = [pl for p in self._paths() if (pl := self.plans.get(p)) and pl.changes and self.avail[p].ok]
        answers = {}
        if any(pl.overwrite or pl.remove for pl in todo):
            dlg = ConfirmDialog(self, todo)
            if dlg.exec() != QDialog.DialogCode.Accepted:
                return
            answers = dlg.answers()
        jobs = []
        for pl in todo:
            ow, rm = answers.get(pl.path, (False, False))
            size = pl.new_bytes + (pl.overwrite_bytes if ow else 0)
            if pl.new or (ow and pl.overwrite) or (rm and pl.remove):
                jobs.append((pl, ow, rm, size))
        total = sum(j[3] for j in jobs) or 1
        self.busy = True
        self._cancel = False
        self._update_buttons()
        self.cancel_btn.show()
        self.bar.setRange(0, 1000); self.bar.setValue(0); self.bar.show()
        self._started = time.monotonic()

        def work():
            outcomes, before = [], 0
            self.bus.progress.emit(0, total, "Bitwarden: syncing the vault and copying it…")
            ok, said = sb.bitwarden_backup()           # every backup, even with no file changed
            outcomes.append(sb.Outcome(BITWARDEN, ok, said))
            for pl, ow, rm, size in jobs:
                if self._cancel:
                    break
                self.bus.progress.emit(before, total, pl.path)
                o = sb.run(pl, ow, rm, lambda b, base=before, s=size, p=pl.path:
                           self.bus.progress.emit(base + min(b, s), total, p), lambda: self._cancel)
                outcomes.append(o)
                before += size
            snap = ""
            if any(o.ok or o.path == BITWARDEN and "copied" in o.text for o in outcomes):
                self.bus.progress.emit(total, total, "Taking a snapshot…")
                ok, said = sb.snapshot()
                snap = f"snapshot {said}" if ok else f"no snapshot: {said}"
            self.bus.finished.emit(outcomes, snap)
        threading.Thread(target=work, daemon=True).start()

    def cancel(self) -> None:
        self._cancel = True
        self.status.setText("Stopping…")

    def _progress(self, done: int, total: int, what: str) -> None:
        self.bar.setValue(int(1000 * done / total) if total else 0)
        self.bar.setFormat(f"{human(done)} / {human(total)}  (%p%)")
        secs = time.monotonic() - self._started
        speed = done / secs if secs > 1 and done else 0
        left = f" · {int((total - done) / speed // 60)} min {int((total - done) / speed % 60)} s left" if speed else ""
        self.status.setText(f"{what}" + (f"\n{human(speed)}/s{left}" if speed else ""))

    def _finished(self, outcomes: list, snap: str) -> None:
        self.busy = False
        self.cancel_btn.hide(); self.bar.hide()
        bw = next((o for o in outcomes if o.path == BITWARDEN), None)
        outcomes = [o for o in outcomes if o.path != BITWARDEN]
        bad = [o for o in outcomes if not o.ok] + ([bw] if bw and not bw.ok else [])
        if self._cancel:
            text = "Cancelled"
        elif any(not o.ok for o in outcomes):
            text = f"{len(outcomes) - len(bad)} of {len(outcomes)} done"
        else:
            text = f"Done: {len(outcomes)} path{'s' if len(outcomes) != 1 else ''}"
        if bw and bw.ok:
            text += f" · Bitwarden: {bw.text}"
        text += f" · {snap}" if snap else ""
        lines = [text] + [f"<span style='color:{RED}'>{o.path}: {o.text}</span>" for o in bad]
        self._result = "<br>".join(lines)
        self.status.setText(self._result)
        self.cfg["last"][sb.OS_KEY] = {"at": time.time(), "text": text}
        sb.save_config(self.cfg)
        self._show_last()
        self.check()

    def closeEvent(self, ev) -> None:
        if self.busy and not self._cancel:
            if QMessageBox.question(self, TITLE, "A backup is running. Stop it and close?") \
                    != QMessageBox.StandardButton.Yes:
                ev.ignore()
                return
        self._cancel = True
        sb.stop_running()            # rsync would go on without the window
        super().closeEvent(ev)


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
