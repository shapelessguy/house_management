"""The Folder Icon window: the folder's icon, the Linux / Both / Windows slider, and
"Choose from system", "Choose from internet", "Delete icon". It never changes size (the
compositor may not follow a window that grows): Delete is always there, greyed out when there is
nothing to delete."""
from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (
    QApplication, QCommandLinkButton, QDialog, QFileDialog, QHBoxLayout, QLabel, QLayout,
    QMessageBox, QPushButton, QSizePolicy, QSlider, QVBoxLayout, QWidget,
)

from . import APP_ICON_SVG, FolderOps
from . import files as F
from .image_dialog import choose_image

WIDTH = 430


class FolderIconDialog(QDialog):
    def __init__(self, folder: Path, ops: FolderOps):
        super().__init__()
        self.folder, self.ops = folder, ops
        self.setWindowTitle(f"Folder icon — {folder.name}")
        self.setWindowIcon(QIcon(str(APP_ICON_SVG)))

        # header: the icon, the folder, what it has
        self.preview = QLabel(alignment=Qt.AlignCenter)
        self.preview.setFixedSize(112, 112)
        name = QLabel(f"<b style='font-size:14pt'>{folder.name}</b>", textFormat=Qt.RichText)
        path = QLabel(str(folder.parent), wordWrap=True)
        path.setStyleSheet("color: palette(placeholder-text);")
        self.state = QLabel()
        self.info_layout = info = QVBoxLayout()
        info.addStretch()
        info.addWidget(name)
        info.addWidget(path)
        info.addWidget(self.state)
        info.addStretch()
        self.header_box = QWidget()
        header = QHBoxLayout(self.header_box)
        header.setContentsMargins(0, 0, 0, 0)
        header.addWidget(self.preview)
        header.addSpacing(8)
        header.addLayout(info, 1)
        self.header_box.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)

        # the slider: Linux only, Both, Windows only
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(0, len(F.TARGETS) - 1)
        self.slider.setPageStep(1)
        self.slider.setTickPosition(QSlider.TicksBelow)
        self.slider.setTickInterval(1)
        self.slider.valueChanged.connect(self.target_changed)
        self.target_labels = []
        labels_row = QHBoxLayout()
        labels_row.setContentsMargins(0, 0, 0, 0)
        for i, t in enumerate(F.TARGETS):
            lab = QLabel(F.TARGET_LABELS[t])
            lab.setAlignment([Qt.AlignLeft, Qt.AlignHCenter, Qt.AlignRight][i] | Qt.AlignVCenter)
            lab.setCursor(Qt.PointingHandCursor)
            lab.mousePressEvent = lambda _e, i=i: self.slider.setValue(i)
            self.target_labels.append(lab)
            labels_row.addWidget(lab, 1)
        self.target_box = QWidget()
        tl = QVBoxLayout(self.target_box)
        tl.setContentsMargins(4, 0, 4, 0)
        tl.setSpacing(2)
        tl.addWidget(QLabel("<b>Use the icon on</b>", textFormat=Qt.RichText))
        tl.addWidget(self.slider)
        tl.addLayout(labels_row)
        self.target_box.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)

        # the three choices
        self.btn_system = QCommandLinkButton("Choose from system", "Pick an image file on this computer")
        self.btn_system.setIcon(QIcon.fromTheme("document-open"))
        self.btn_system.clicked.connect(self.choose_from_system)
        self.btn_internet = QCommandLinkButton("Choose from internet",
                                               "Find an image online; it's saved in your icon library")
        self.btn_internet.setIcon(QIcon.fromTheme("internet-web-browser"))
        self.btn_internet.clicked.connect(self.choose_from_internet)
        self.btn_delete = QCommandLinkButton("Delete icon", "")
        self.btn_delete.setIcon(QIcon.fromTheme("edit-delete"))
        self.btn_delete.clicked.connect(self.delete_icon)
        self.buttons = (self.btn_system, self.btn_internet, self.btn_delete)
        for btn in self.buttons:
            btn.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
            btn.setMinimumWidth(WIDTH)

        # footer: the library, Close
        self.library_label = QLabel(textFormat=Qt.RichText)
        self.library_label.setStyleSheet("color: palette(placeholder-text);")
        self.library_label.linkActivated.connect(lambda _: self.pick_library())
        close = QPushButton(QIcon.fromTheme("dialog-close"), "Close")
        close.clicked.connect(self.accept)
        footer = QHBoxLayout()
        footer.addWidget(self.library_label, 1)
        footer.addWidget(close)

        layout = QVBoxLayout(self)
        layout.setSizeConstraint(QLayout.SetFixedSize)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.addWidget(self.header_box)
        layout.addSpacing(10)
        layout.addWidget(self.target_box)
        layout.addSpacing(8)
        for btn in self.buttons:
            layout.addWidget(btn)
        layout.addSpacing(6)
        layout.addLayout(footer)

        self._screen_hooked = False
        self.load_target()
        self.refresh()
        self.fit()

    # ------------------------------------------------------------ size

    def fit(self):
        """Fixed heights from the fonts of the screen it is on, and the window to match."""
        self.header_box.setMinimumHeight(max(self.preview.height(), self.info_layout.sizeHint().height()))
        self.target_box.setFixedHeight(self.target_box.sizeHint().height())
        for btn in self.buttons:
            btn.setFixedHeight(btn.heightForWidth(WIDTH))
        self.layout().invalidate()
        self.layout().activate()
        self.setFixedSize(self.layout().sizeHint())

    def showEvent(self, event):
        super().showEvent(event)
        if not self._screen_hooked and self.windowHandle():
            self.windowHandle().screenChanged.connect(lambda _: QTimer.singleShot(0, self.fit))
            self._screen_hooked = True
        QTimer.singleShot(0, self.fit)

    # ------------------------------------------------------------ the slider

    def target(self) -> str:
        return F.TARGETS[self.slider.value()]

    def load_target(self):
        """What the folder has; for a folder without an icon, the remembered default."""
        detected = F.detect_target(self.folder)
        self.slider.blockSignals(True)
        self.slider.setValue(F.TARGETS.index(detected or F.default_target()))
        self.slider.blockSignals(False)
        self.mark_target()

    def mark_target(self):
        for i, lab in enumerate(self.target_labels):
            f = lab.font()
            f.setBold(i == self.slider.value())
            lab.setFont(f)

    def target_changed(self, _value):
        target = self.target()
        self.mark_target()
        F.remember("target", target)
        if not (self.folder / F.ICO_NAME).exists():
            self.refresh(f"Next icon: {F.TARGET_LABELS[target].lower()}")
            return
        try:
            F.apply_target(self.folder, target, self.ops)
        except Exception as e:
            QMessageBox.critical(self, "Folder icon", f"Couldn't change where the icon is used:\n{e}")
            self.load_target()
            return
        self.applied(f"Now: {F.TARGET_LABELS[target].lower()} ✓")

    # ------------------------------------------------------------ showing it

    def applied(self, message: str):
        """A Linux icon on a network drive: the file manager must be told to read it (silently)."""
        if self.target() in (F.LINUX, F.BOTH) and self.ops.is_network(self.folder):
            try:
                if self.ops.allow_network_icons():
                    message += " · restart the file manager"
            except Exception as e:
                message += f" · couldn't enable icons on network drives: {e}"
        self.refresh(message)

    def refresh(self, message: str = ""):
        ico = self.folder / F.ICO_NAME
        custom = F.has_custom_icon(self.folder)
        pix = QPixmap()
        if ico.exists():
            try:
                pix = QPixmap.fromImage(F.make_square(F.load_image(ico)))
            except ValueError:
                pass
        if pix.isNull():
            pix = QIcon.fromTheme("folder").pixmap(96, 96)
        self.preview.setPixmap(pix.scaled(96, 96, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        self.btn_delete.setEnabled(custom)
        self.btn_delete.setDescription("Remove the custom icon and go back to the default" if custom
                                       else "This folder has no custom icon")
        detected = F.detect_target(self.folder)
        where = {F.LINUX: "Linux", F.WINDOWS: "Windows", F.BOTH: "Linux and Windows"}.get(detected)
        self.state.setText(message or (f"Custom icon on {where}" if where else
                                       "Custom icon" if custom else "Default icon"))
        lib = F.get_library()
        self.library_label.setText(f"Icon library: {lib.name if lib else 'not set'} · <a href='change'>Change…</a>")
        self.library_label.setToolTip(str(lib) if lib else "Folder where icons from the internet are saved")

    # ------------------------------------------------------------ the choices

    def choose_from_system(self):
        src = choose_image(self, "Choose an icon image", F.last_pick_dir(), F.IMAGE_FILTER)
        if not src:
            return
        F.remember("last_pick_dir", str(Path(src).parent))
        try:
            F.set_icon(self.folder, Path(src), self.target(), self.ops)
        except Exception as e:
            QMessageBox.critical(self, "Folder icon", f"Couldn't set the icon:\n{e}")
            return
        self.applied("Icon set ✓")

    def pick_library(self, reason: str = "") -> bool:
        """Ask for the icon library until a usable folder is chosen, or the user cancels."""
        if reason:
            box = QMessageBox(QMessageBox.Information, "Icon library",
                              f"{reason}\n\nIcons you get from the internet are downloaded into a folder "
                              "of your choice first. Please pick that folder.",
                              QMessageBox.Ok | QMessageBox.Cancel, self)
            if box.exec() != QMessageBox.Ok:
                return False
        current = F.settings().value("library", "", type=str)
        start = current if current and Path(current).is_dir() else str(Path.home() / "Pictures")
        while True:
            path = QFileDialog.getExistingDirectory(self, "Folder for downloaded icons", start)
            if not path:
                return False
            problem = F.library_problem(path)
            if not problem:
                F.remember("library", str(Path(path)))
                self.refresh()
                return True
            QMessageBox.warning(self, "Icon library", problem + "\n\nPlease pick another folder.")
            start = path

    def choose_from_internet(self):
        if F.get_library() is None:
            if not self.pick_library(F.library_problem(F.settings().value("library", "", type=str))):
                return
        library = F.get_library()
        from .picker import InternetPicker
        picker = InternetPicker(self, library)
        if picker.exec() == QDialog.Accepted and picker.choice:
            url, name, data = picker.choice
            self.apply_from_url(url, library, name, data)

    def apply_from_url(self, url: str, library: Path, name: str = "", data: bytes | None = None):
        """Into the library (downloaded, unless the picker has the bytes), then the folder's icon."""
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            src = (F.save_to_library(data, library, name) if data
                   else F.download_to_library(url, library, name))
            F.set_icon(self.folder, src, self.target(), self.ops)
        except Exception as e:
            QApplication.restoreOverrideCursor()
            QMessageBox.critical(self, "Folder icon", f"Couldn't use that image:\n{e}")
            return
        QApplication.restoreOverrideCursor()
        self.applied(f"Icon set ✓ (saved as {src.name})")

    def delete_icon(self):
        if QMessageBox.question(self, "Folder icon",
                                f"Remove the custom icon from “{self.folder.name}”?") != QMessageBox.Yes:
            return
        try:
            F.remove_icon(self.folder, self.ops)
        except Exception as e:
            QMessageBox.critical(self, "Folder icon", f"Couldn't remove the icon:\n{e}")
            return
        self.load_target()
        self.refresh("Icon removed ✓")


def main(ops: FolderOps, argv: list[str]) -> int:
    app = QApplication(argv)
    app.setApplicationName("Folder icon")
    app.setWindowIcon(QIcon(str(APP_ICON_SVG)))      # its dialogs and message boxes too
    if len(argv) != 2 or not Path(argv[1]).is_dir():
        QMessageBox.warning(None, "Folder icon", "Open it on a folder: right-click a folder → Folder icon…")
        return 1
    folder = Path(argv[1]).resolve()
    if not os.access(folder, os.W_OK):
        QMessageBox.warning(None, "Folder icon", f"You can't write to:\n{folder}")
        return 1
    dlg = FolderIconDialog(folder, ops)
    dlg.show()
    return app.exec()
