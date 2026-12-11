"""The Folder Icon window's internet picker: search Iconify (icons) and Openverse (free-licensed images),
or paste an image link. The dialog only *chooses*; app.py downloads and applies.

After exec() == Accepted, `picker.choice` is (url, suggested_file_name, data):
data is the image bytes when the picker already has them (Iconify icons), else None.
"""

import json
import re
import urllib.parse
from pathlib import Path

from PySide6.QtCore import QByteArray, QRectF, QSize, Qt, QUrl
from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPixmap
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QColorDialog, QDialog, QHBoxLayout, QLabel, QLineEdit, QListView, QListWidget,
    QListWidgetItem, QPushButton, QTabWidget, QVBoxLayout, QWidget,
)

USER_AGENT = b"CyanManager-folder-icon/1.0"
ICONIFY = "https://api.iconify.design"
OPENVERSE = "https://api.openverse.org/v1/images/"
ICONIFY_PAGE = 96
ICONIFY_MAX = 999  # Iconify has no paging: "load more" asks again with a bigger limit
OPENVERSE_PAGE = 20  # API limit without an account
PREVIEW = 128


def safe_name(text: str, fallback: str = "image") -> str:
    text = re.sub(r"[^\w\- ]+", "_", text).strip(" ._")
    return (text or fallback)[:80]


def svg_image(data: bytes, size: int, color: str = "") -> QImage:
    """Render SVG bytes into a size x size image (aspect kept, centred). currentColor -> color."""
    if color:
        data = data.replace(b"currentColor", color.encode())
    renderer = QSvgRenderer(QByteArray(data))
    img = QImage(size, size, QImage.Format_ARGB32)
    img.fill(Qt.transparent)
    if renderer.isValid():
        vb = renderer.defaultSize()
        w, h = (size, size) if vb.isEmpty() else (vb.width(), vb.height())
        s = size / max(w, h)
        dw, dh = w * s, h * s
        p = QPainter(img)
        renderer.render(p, QRectF((size - dw) / 2, (size - dh) / 2, dw, dh))
        p.end()
    return img


def raster_image(data: bytes, size: int) -> QImage:
    img = QImage.fromData(data)
    if img.isNull():
        return img
    return img.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation)


def square(img: QImage, size: int) -> QPixmap:
    canvas = QPixmap(size, size)
    canvas.fill(Qt.transparent)
    if not img.isNull():
        p = QPainter(canvas)
        p.drawImage((size - img.width()) // 2, (size - img.height()) // 2, img)
        p.end()
    return canvas


def iconify_svg(icon_set: dict, name: str):
    """Build an SVG from Iconify icon-set JSON (follows simple aliases)."""
    icons, aliases = icon_set.get("icons", {}), icon_set.get("aliases", {})
    seen = set()
    while name not in icons and name in aliases and name not in seen:
        seen.add(name)
        name = aliases[name].get("parent", "")
    icon = icons.get(name)
    if not icon or "body" not in icon:
        return None
    w = icon.get("width", icon_set.get("width", 16))
    h = icon.get("height", icon_set.get("height", 16))
    left, top = icon.get("left", icon_set.get("left", 0)), icon.get("top", icon_set.get("top", 0))
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" '
            f'viewBox="{left} {top} {w} {h}">{icon["body"]}</svg>').encode()


class Net:
    """Tiny async GET helper; callbacks get (bytes | None, error str)."""

    def __init__(self, parent):
        self.nam = QNetworkAccessManager(parent)
        self.nam.setTransferTimeout(30000)

    def get(self, url: str, callback):
        req = QNetworkRequest(QUrl(url))
        req.setRawHeader(b"User-Agent", USER_AGENT)
        req.setAttribute(QNetworkRequest.RedirectPolicyAttribute,
                         QNetworkRequest.NoLessSafeRedirectPolicy)
        reply = self.nam.get(req)

        def done():
            if reply.error() == QNetworkReply.NoError:
                callback(bytes(reply.readAll()), "")
            else:
                callback(None, reply.errorString())
            reply.deleteLater()

        reply.finished.connect(done)
        return reply


class SearchTab(QWidget):
    """Search box + result grid + 'Load more'. Subclasses fill in the source specifics."""

    placeholder = ""
    thumb_size = 64

    def __init__(self, picker):
        super().__init__()
        self.picker, self.net = picker, picker.net
        self.query, self.page, self.generation = "", 0, 0
        self.thumbs = {}  # url -> raw bytes

        self.search = QLineEdit(placeholderText=self.placeholder, clearButtonEnabled=True)
        self.search.returnPressed.connect(self.new_search)
        go = QPushButton(QIcon.fromTheme("search"), "Search")
        go.clicked.connect(self.new_search)
        top = QHBoxLayout()
        top.addWidget(self.search, 1)
        top.addWidget(go)
        self.extra_controls(top)

        self.grid = QListWidget()
        self.grid.setViewMode(QListView.IconMode)
        self.grid.setResizeMode(QListView.Adjust)
        self.grid.setMovement(QListView.Static)
        self.grid.setUniformItemSizes(True)
        self.grid.setIconSize(QSize(self.thumb_size, self.thumb_size))
        self.grid.setGridSize(QSize(self.thumb_size + 24, self.thumb_size + 24))
        self.grid.setSpacing(4)
        self.grid.currentItemChanged.connect(lambda cur, _: cur and self.selected(cur))
        self.grid.itemDoubleClicked.connect(lambda _: self.picker.accept_choice())

        self.status = QLabel()
        self.more = QPushButton("Load more")
        self.more.clicked.connect(self.load_page)
        self.more.hide()
        bottom = QHBoxLayout()
        bottom.addWidget(self.status, 1)
        bottom.addWidget(self.more)

        lay = QVBoxLayout(self)
        lay.addLayout(top)
        lay.addWidget(self.grid, 1)
        lay.addLayout(bottom)

    def extra_controls(self, layout):
        pass

    def new_search(self):
        q = self.search.text().strip()
        if not q:
            return
        self.query, self.page = q, 0
        self.generation += 1
        self.grid.clear()
        self.thumbs.clear()
        self.picker.clear_choice()
        self.load_page()

    def load_page(self):
        gen = self.generation
        self.more.setEnabled(False)
        self.status.setText("Searching…")

        def done(data, err):
            if gen != self.generation:
                return  # a newer search started
            self.more.setEnabled(True)
            if data is None:
                self.status.setText(f"Search failed: {err}")
                return
            try:
                items, has_more = self.parse(json.loads(data))
            except (ValueError, KeyError, TypeError) as e:
                self.status.setText(f"Unexpected answer from the service: {e}")
                return
            self.page += 1
            self.fetch_thumbs([self.add_item(info) for info in items], gen)
            n = self.grid.count()
            self.status.setText(f"{n} result{'s' if n != 1 else ''}" if n else "Nothing found")
            self.more.setVisible(has_more)

        self.net.get(self.search_url(), done)

    def add_item(self, info):
        item = QListWidgetItem(info.get("label", ""))
        item.setData(Qt.UserRole, info)
        item.setToolTip(info.get("tooltip", ""))
        item.setSizeHint(QSize(self.thumb_size + 20, self.thumb_size + 20))
        self.grid.addItem(item)
        return item

    def show_thumb(self, item, data: bytes):
        info = item.data(Qt.UserRole)
        self.thumbs[info["thumb"]] = data
        item.setIcon(QIcon(self.render(data, self.thumb_size)))
        if item is self.grid.currentItem():
            self.selected(item)  # selected before its picture arrived

    def fetch_thumbs(self, items, gen):
        """Default: one request per thumbnail (fine for 20 images a page)."""
        for item in items:
            def got(data, _err, item=item):
                if gen == self.generation and data is not None:
                    self.show_thumb(item, data)
            self.net.get(item.data(Qt.UserRole)["thumb"], got)

    def selected(self, item):
        info = item.data(Qt.UserRole)
        data = self.thumbs.get(info["thumb"])
        pix = self.render(data, PREVIEW) if data else QPixmap()
        self.picker.set_choice(self.final_url(info), info["name"], pix, info.get("details", ""))

    # subclasses:
    def search_url(self) -> str: ...
    def parse(self, data) -> tuple: ...
    def render(self, data: bytes, size: int) -> QPixmap: ...
    def final_url(self, info) -> str: return info["url"]


class IconsTab(SearchTab):
    placeholder = "Search icons, e.g. steam, music, folder, game controller…"
    thumb_size = 56

    def extra_controls(self, layout):
        self.color = QColor("#e8e8e8")
        self.color_btn = QPushButton()
        self.color_btn.setToolTip("Colour for single-colour icons (multi-colour icons keep their own colours)")
        self.color_btn.clicked.connect(self.pick_color)
        self.update_color_btn()
        layout.addWidget(self.color_btn)

    def update_color_btn(self):
        pm = QPixmap(16, 16)
        pm.fill(self.color)
        self.color_btn.setIcon(QIcon(pm))
        self.color_btn.setText("Colour")

    def pick_color(self):
        c = QColorDialog.getColor(self.color, self, "Icon colour")
        if not c.isValid():
            return
        self.color = c
        self.update_color_btn()
        for i in range(self.grid.count()):  # recolour from cache, no new downloads
            item = self.grid.item(i)
            data = self.thumbs.get(item.data(Qt.UserRole)["thumb"])
            if data:
                item.setIcon(QIcon(self.render(data, self.thumb_size)))
        if self.grid.currentItem():
            self.selected(self.grid.currentItem())

    def search_url(self):
        self.limit = min((self.page + 1) * ICONIFY_PAGE, ICONIFY_MAX)
        q = urllib.parse.urlencode({"query": self.query, "limit": self.limit})
        return f"{ICONIFY}/search?{q}"

    def parse(self, data):
        items, icons = [], data.get("icons", [])
        for full in icons[self.grid.count():]:  # only the ones not shown yet
            prefix, _, name = full.partition(":")
            items.append({
                "thumb": f"{ICONIFY}/{prefix}/{name}.svg",
                "prefix": prefix, "icon": name,
                "name": safe_name(f"{prefix}-{name}") + ".svg",
                "tooltip": full,
                "details": f"<b>{name}</b><br>Icon set: {prefix}<br>Source: Iconify",
            })
        return items, len(icons) >= self.limit and self.limit < ICONIFY_MAX

    def fetch_thumbs(self, items, gen):
        """One request per icon set (Iconify answers 429 if every icon is fetched on its own)."""
        by_prefix = {}
        for item in items:
            info = item.data(Qt.UserRole)
            by_prefix.setdefault(info["prefix"], []).append(item)
        for prefix, group in by_prefix.items():
            names = ",".join(i.data(Qt.UserRole)["icon"] for i in group)
            url = f"{ICONIFY}/{prefix}.json?" + urllib.parse.urlencode({"icons": names})

            def got(data, _err, group=group):
                if gen != self.generation or data is None:
                    return
                try:
                    icon_set = json.loads(data)
                except ValueError:
                    return
                for item in group:
                    svg = iconify_svg(icon_set, item.data(Qt.UserRole)["icon"])
                    if svg:
                        self.show_thumb(item, svg)

            self.net.get(url, got)

    def render(self, data, size):
        return square(svg_image(data, size, self.color.name()), size)

    def selected(self, item):
        info = item.data(Qt.UserRole)
        data = self.thumbs.get(info["thumb"])
        if not data:
            self.picker.set_choice(self.final_url(info), info["name"], QPixmap(), info["details"])
            return
        # the final SVG is built from data we already have: coloured, no second request
        svg = re.sub(rb'width="[^"]*" height="[^"]*"', b'width="256" height="256"', data, count=1)
        svg = svg.replace(b"currentColor", self.color.name().encode())
        self.picker.set_choice(self.final_url(info), info["name"], self.render(data, PREVIEW),
                               info["details"], svg)

    def final_url(self, info):
        q = urllib.parse.urlencode({"height": 256, "color": self.color.name()})
        return f"{ICONIFY}/{info['prefix']}/{info['icon']}.svg?{q}"


class ImagesTab(SearchTab):
    placeholder = "Search free-licensed pictures, e.g. mountains, retro computer, cat…"
    thumb_size = 96

    def search_url(self):
        q = urllib.parse.urlencode({"q": self.query, "page_size": OPENVERSE_PAGE,
                                    "page": self.page + 1})
        return f"{OPENVERSE}?{q}"

    def parse(self, data):
        items = []
        for r in data.get("results", []):
            if not r.get("url") or not r.get("thumbnail"):
                continue
            title = r.get("title") or "image"
            ext = Path(urllib.parse.urlparse(r["url"]).path).suffix.lower()
            if not re.fullmatch(r"\.(png|jpe?g|webp|svg|gif|bmp|tiff?)", ext):
                ext = ""
            lic = f"CC {r.get('license', '').upper()}".strip() if r.get("license") else "unknown licence"
            size = f"{r['width']}×{r['height']}" if r.get("width") and r.get("height") else ""
            creator = r.get("creator") or "unknown"
            items.append({
                "thumb": r["thumbnail"], "url": r["url"],
                "name": safe_name(title) + ext,
                "tooltip": f"{title} — {creator}",
                "details": f"<b>{title}</b><br>by {creator}<br>{lic}{' · ' + size if size else ''}"
                           f"<br>Source: {r.get('source', 'Openverse')}",
            })
        return items, self.page + 1 < data.get("page_count", 0)

    def render(self, data, size):
        return square(raster_image(data, size), size)


class LinkTab(QWidget):
    def __init__(self, picker):
        super().__init__()
        self.picker, self.net = picker, picker.net
        self.last = None  # last good preview, restored when you come back to this tab
        self.edit = QLineEdit(placeholderText="https://… (right-click an image in your browser → Copy image address)",
                              clearButtonEnabled=True)
        self.edit.returnPressed.connect(self.load)
        go = QPushButton(QIcon.fromTheme("view-preview"), "Preview")
        go.clicked.connect(self.load)
        row = QHBoxLayout()
        row.addWidget(self.edit, 1)
        row.addWidget(go)
        self.status = QLabel("Paste the address of an image, then press Preview.")
        self.status.setWordWrap(True)
        lay = QVBoxLayout(self)
        lay.addLayout(row)
        lay.addWidget(self.status)
        lay.addStretch()

    def load(self):
        url = self.edit.text().strip()
        if urllib.parse.urlparse(url).scheme not in ("http", "https"):
            self.status.setText("That doesn't look like a web address (it should start with https://).")
            return
        self.picker.clear_choice()
        self.last = None
        self.status.setText("Loading…")

        def done(data, err):
            if url != self.edit.text().strip():
                return
            if data is None:
                self.status.setText(f"Couldn't load it: {err}")
                return
            is_svg = data.lstrip()[:5] in (b"<?xml", b"<svg ") or b"<svg" in data[:500]
            img = svg_image(data, PREVIEW) if is_svg else raster_image(data, PREVIEW)
            if img.isNull():
                self.status.setText("That address isn't an image I can read. "
                                    "Make sure you copied the image address, not the page address.")
                return
            stem = safe_name(Path(urllib.parse.unquote(urllib.parse.urlparse(url).path)).stem)
            ext = Path(urllib.parse.urlparse(url).path).suffix.lower()
            self.status.setText("Looks good. Press “Use this image”.")
            self.last = (url, stem + (ext if len(ext) <= 5 else ""), square(img, PREVIEW),
                         f"<b>{stem}</b><br>{urllib.parse.urlparse(url).netloc}")
            self.picker.set_choice(*self.last)

        self.net.get(url, done)


class InternetPicker(QDialog):
    def __init__(self, parent, library: Path):
        super().__init__(parent)
        self.setWindowTitle("Choose from internet")
        icon = QIcon.fromTheme("internet-web-browser")
        if not icon.isNull():       # none on Windows: the program's own stays
            self.setWindowIcon(icon)
        self.resize(760, 560)
        self.net = Net(self)
        self.choice = None

        self.tabs = QTabWidget()
        self.icons, self.images, self.link = IconsTab(self), ImagesTab(self), LinkTab(self)
        self.tabs.addTab(self.icons, QIcon.fromTheme("preferences-desktop-icons"), "Icons")
        self.tabs.addTab(self.images, QIcon.fromTheme("image-x-generic"), "Images")
        self.tabs.addTab(self.link, QIcon.fromTheme("insert-link"), "Link")
        self.tabs.currentChanged.connect(self.tab_changed)

        self.preview = QLabel(alignment=Qt.AlignCenter)
        self.preview.setFixedSize(PREVIEW + 8, PREVIEW + 8)
        self.details = QLabel(wordWrap=True, textFormat=Qt.RichText)
        self.details.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        where = QLabel(f"Will be saved in: {library}")
        where.setStyleSheet("color: palette(placeholder-text);")
        where.setWordWrap(True)
        self.use = QPushButton(QIcon.fromTheme("dialog-ok-apply"), "Use this image")
        self.use.setDefault(True)
        self.use.clicked.connect(self.accept_choice)
        cancel = QPushButton(QIcon.fromTheme("dialog-cancel"), "Cancel")
        cancel.clicked.connect(self.reject)
        buttons = QVBoxLayout()
        buttons.addStretch()
        buttons.addWidget(self.use)
        buttons.addWidget(cancel)
        info = QVBoxLayout()
        info.addWidget(self.details, 1)
        info.addWidget(where)
        bottom = QHBoxLayout()
        bottom.addWidget(self.preview)
        bottom.addLayout(info, 1)
        bottom.addLayout(buttons)

        lay = QVBoxLayout(self)
        lay.addWidget(self.tabs, 1)
        lay.addLayout(bottom)
        self.clear_choice()
        self.icons.search.setFocus()

    def tab_changed(self, _):
        tab = self.tabs.currentWidget()
        current = getattr(tab, "grid", None) and tab.grid.currentItem()
        if current:
            tab.selected(current)  # what you selected there before is still the choice
        elif getattr(tab, "last", None):
            self.set_choice(*tab.last)
        else:
            self.clear_choice()

    def clear_choice(self):
        self.choice = None
        self.preview.setPixmap(QPixmap())
        self.preview.setText("No image\nselected")
        self.details.setText("")
        self.use.setEnabled(False)

    def set_choice(self, url, name, pixmap, details, data=None):
        self.choice = (url, name, data)
        self.preview.setPixmap(pixmap)
        self.details.setText(details)
        self.use.setEnabled(True)

    def accept_choice(self):
        if self.choice:
            self.accept()
