"""A program's icon on Linux, as the menu shows it (the freedesktop icon theme spec, simplified).

app_id (a window's desktop entry) -> that entry's Icon= -> a file of the user's icon theme,
then the themes it inherits, hicolor, /usr/share/pixmaps. Without an entry, the app_id or the
exe's name are tried as icon names themselves (many programs name their icon so).
Each theme is indexed once (name -> files); scalable SVGs are preferred, else the PNG nearest
above the size asked. A program installed since is found too: a miss reads everything again
(at most every REINDEX seconds).
"""
from __future__ import annotations

import configparser
import os
import re
import shlex
import threading
import time
from pathlib import Path

from .catalog import data_dirs, read_entry

_MIME = {".svg": "image/svg+xml", ".png": "image/png"}
_SIZE = re.compile(r"(\d+)(?:x\d+)?(?:@\d+x?)?$")


def _kde_theme() -> str:
    cfg = configparser.RawConfigParser(strict=False)
    cfg.read(os.path.expanduser("~/.config/kdeglobals"), encoding="utf-8")
    return cfg.get("Icons", "Theme", fallback="breeze")


def _icon_dirs() -> list[Path]:
    return [Path(os.path.expanduser("~/.icons"))] + [d / "icons" for d in data_dirs()]


class ThemeIcons:
    REINDEX = 10.0

    def __init__(self):
        self._read_at = time.monotonic()
        self._lock = threading.Lock()
        self._index: dict[str, dict[str, list[Path]]] = {}   # theme -> icon name -> files
        self._entries: dict[str, str] | None = None          # desktop entry id (casefolded) -> Icon=
        self._themes: list[str] | None = None

    # ------------------------------------------------------------ themes

    def _theme_chain(self) -> list[str]:
        if self._themes is None:
            chain, todo = [], [_kde_theme()]
            while todo:
                t = todo.pop(0)
                if t in chain:
                    continue
                chain.append(t)
                for base in _icon_dirs():
                    index = base / t / "index.theme"
                    if index.is_file():
                        cfg = configparser.RawConfigParser(strict=False)
                        cfg.read(index, encoding="utf-8")
                        todo += [x.strip() for x in cfg.get("Icon Theme", "Inherits", fallback="").split(",") if x.strip()]
                        break
            for t in ("breeze", "hicolor"):
                if t not in chain:
                    chain.append(t)
            self._themes = chain
        return self._themes

    def _theme_index(self, theme: str) -> dict[str, list[Path]]:
        if theme not in self._index:
            idx: dict[str, list[Path]] = {}
            for base in _icon_dirs():
                root = base / theme
                if not root.is_dir():
                    continue
                for dirpath, _dirs, files in os.walk(root, followlinks=True):
                    for f in files:
                        stem, ext = os.path.splitext(f)
                        if ext in _MIME:
                            idx.setdefault(stem, []).append(Path(dirpath) / f)
            self._index[theme] = idx
        return self._index[theme]

    @staticmethod
    def _best(paths: list[Path], size: int) -> Path | None:
        def score(p: Path):
            parts = p.parts
            apps = any(x == "apps" for x in parts)
            if p.suffix == ".svg":
                return (apps, 2, 0)
            n = next((int(m.group(1)) for x in reversed(parts) if (m := _SIZE.match(x))), 0)
            fit = -abs(n - size) if n >= size else -1000 + n   # nearest size at or above, else biggest
            return (apps, 1, fit)
        return max(paths, key=score) if paths else None

    def _find_name(self, name: str, size: int) -> Path | None:
        if not name:
            return None
        if os.path.isabs(name):
            p = Path(name)
            return p if p.is_file() and p.suffix in _MIME else None
        if os.path.splitext(name)[1] in _MIME:        # Icon=foo.png: the spec says no extension, some write one
            name = os.path.splitext(name)[0]
        for theme in self._theme_chain():
            hit = self._best(self._theme_index(theme).get(name, []), size)
            if hit:
                return hit
        for ext in (".svg", ".png"):
            p = Path("/usr/share/pixmaps") / (name + ext)
            if p.is_file():
                return p
        return None

    # ------------------------------------------------------------ desktop entries

    def _entry_icons(self) -> dict[str, str]:
        if self._entries is None:
            out: dict[str, str] = {}
            for base in data_dirs():
                apps = base / "applications"
                if not apps.is_dir():
                    continue
                for path in apps.rglob("*.desktop"):
                    eid = str(path.relative_to(apps))[: -len(".desktop")].replace(os.sep, "-").casefold()
                    if eid in out:
                        continue
                    e = read_entry(path)
                    if e and e.get("Icon"):
                        out[eid] = e["Icon"]
                        wm = e.get("StartupWMClass", "").casefold()
                        if wm and wm not in out:          # windows named after their WM class
                            out[wm] = e["Icon"]
                        try:                              # and the program it starts, by path
                            prog = shlex.split(e.get("Exec", ""))[0]
                        except (ValueError, IndexError):
                            prog = ""
                        if os.path.isabs(prog):
                            out.setdefault("exe:" + prog, e["Icon"])
            self._entries = out
        return self._entries

    # ------------------------------------------------------------ IconProvider

    def icon(self, app_id: str = "", exe: str = "", size: int = 48) -> tuple[bytes, str] | None:
        with self._lock:
            hit = self._icon(app_id, exe, size)
            if hit is None and time.monotonic() - self._read_at > self.REINDEX:
                self._index, self._entries, self._themes = {}, None, None
                self._read_at = time.monotonic()
                hit = self._icon(app_id, exe, size)
            return hit

    def _icon(self, app_id: str, exe: str, size: int) -> tuple[bytes, str] | None:
        names = []
        if app_id:
            names += [self._entry_icons().get(app_id.casefold(), ""), app_id, app_id.casefold()]
        if exe:
            stem = Path(exe).stem
            names += [self._entry_icons().get("exe:" + exe, ""), self._entry_icons().get(stem.casefold(), ""),
                      stem, stem.casefold()]
        for n in names:
            p = self._find_name(n, size)
            if p:
                try:
                    return p.read_bytes(), _MIME[p.suffix]
                except OSError:
                    continue
        return None
