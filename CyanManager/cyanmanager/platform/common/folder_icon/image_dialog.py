"""The "Choose an icon image" dialog: Qt's own file dialog on every OS (not the system one), in
icon view, with each image shown as a preview instead of a generic picture icon.

Qt's dialog asks a QFileIconProvider for each file's icon, from its background file-info thread.
So the provider gets a small QImage there (fine off the GUI thread), from the OS thumbnail cache
when it has one (thumbs.py), and hands back a QIcon whose engine turns it into a pixmap when the
view paints, on the GUI thread.
"""
from __future__ import annotations

import threading
from pathlib import Path

from PySide6.QtCore import QFileInfo, QPoint, QRect, QSize, Qt
from PySide6.QtGui import QIcon, QIconEngine, QImage, QPainter, QPixmap
from PySide6.QtWidgets import QAbstractItemView, QFileDialog, QFileIconProvider, QListView, QWidget

from .thumbs import thumbnail

THUMB = 96                         # px, the size previews are shown at
IMAGE_SUFFIXES = {"png", "jpg", "jpeg", "webp", "svg", "svgz", "ico", "bmp", "gif", "tif", "tiff"}
MAX_BYTES = 40 * 1024 * 1024       # bigger files keep the generic icon (too slow to preview)


class _ImageEngine(QIconEngine):
    """A QIcon made from a QImage, turned into pixmaps only when painted (on the GUI thread)."""

    def __init__(self, image: QImage):
        super().__init__()
        self.image = image

    def clone(self) -> QIconEngine:
        return _ImageEngine(self.image)

    def actualSize(self, size: QSize, mode, state) -> QSize:
        return self.image.size().scaled(size, Qt.KeepAspectRatio).boundedTo(self.image.size()) \
            if not self.image.isNull() else size

    def pixmap(self, size: QSize, mode, state) -> QPixmap:
        pm = QPixmap(size)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        self.paint(p, QRect(QPoint(0, 0), size), mode, state)
        p.end()
        return pm

    def paint(self, painter: QPainter, rect: QRect, mode, state) -> None:
        if self.image.isNull():
            return
        img = self.image
        if img.width() > rect.width() or img.height() > rect.height():
            img = img.scaled(rect.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation)
        painter.drawImage(rect.x() + (rect.width() - img.width()) // 2,
                          rect.y() + (rect.height() - img.height()) // 2, img)


class ThumbnailIconProvider(QFileIconProvider):
    """File icons for the dialog: a preview for images, the usual icon for everything else."""

    def __init__(self):
        super().__init__()
        self._cache: dict[tuple[str, int, int], QImage] = {}
        self._lock = threading.Lock()

    def icon(self, what):
        if not isinstance(what, QFileInfo):
            return super().icon(what)
        info = what
        if info.isFile() and info.suffix().lower() in IMAGE_SUFFIXES and 0 < info.size() <= MAX_BYTES:
            key = (info.absoluteFilePath(), info.lastModified().toMSecsSinceEpoch(), info.size())
            with self._lock:
                img = self._cache.get(key)
            if img is None:
                img = thumbnail(info.absoluteFilePath())
                with self._lock:
                    self._cache[key] = img
            if not img.isNull():
                return QIcon(_ImageEngine(img))
        return super().icon(info)


def choose_image(parent: QWidget | None, title: str, start: str, name_filter: str) -> str:
    """Ask for one image file; its path, or "" if cancelled."""
    dlg = QFileDialog(parent, title, start, name_filter)
    dlg.setOption(QFileDialog.DontUseNativeDialog, True)   # the same dialog on Linux and Windows
    dlg.setFileMode(QFileDialog.ExistingFile)
    dlg.setAcceptMode(QFileDialog.AcceptOpen)
    provider = ThumbnailIconProvider()
    dlg.setIconProvider(provider)
    dlg._icon_provider = provider          # the dialog doesn't own it: keep it alive with it
    view = dlg.findChild(QListView, "listView")
    if view is not None:                   # icon view: a grid of previews, names underneath
        view.setViewMode(QListView.IconMode)
        view.setIconSize(QSize(THUMB, THUMB))
        view.setGridSize(QSize(THUMB + 40, THUMB + 44))
        view.setResizeMode(QListView.Adjust)
        view.setMovement(QListView.Static)
        view.setWordWrap(True)
        view.setUniformItemSizes(True)
        view.setSelectionMode(QAbstractItemView.SingleSelection)
    dlg.resize(820, 560)
    if dlg.exec() != QFileDialog.Accepted:
        return ""
    chosen = dlg.selectedFiles()
    return str(Path(chosen[0])) if chosen else ""
