"""Folder Icon: the service puts the menu entry in and takes it out; the files behind an icon
(.ico, .directory, desktop.ini, .hidden) and the slider's Linux / Both / Windows."""
import struct
import time
from pathlib import Path

import pytest

from cyanmanager.services.folder_icon import NAME, FolderIconService


def wait_for(cond, timeout=3.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


class Menu:
    def __init__(self):
        self.on = False

    def installed(self):
        return self.on

    def install(self):
        self.on = True

    def remove(self):
        self.on = False


class Ops:
    """FolderOps that remembers attributes like NTFS would."""
    def __init__(self, network=False):
        self.attrs, self.network, self.allowed, self.notified = {}, network, False, []

    def set_attributes(self, path, add=0, remove=0):
        p = str(path)
        self.attrs[p] = (self.attrs.get(p, 0) | add) & ~remove

    def is_network(self, path):
        return self.network

    def allow_network_icons(self):
        was, self.allowed = self.allowed, True
        return not was

    def changed(self, folder):
        self.notified.append(folder)


# ------------------------------------------------------------ the service

def test_service_is_off_by_default_and_without_a_backend_unavailable(cm):
    s = cm.services.get(NAME)
    assert s.default_enabled is False
    assert s.available == "no folder menu on this platform yet"       # the fake platform has none


def test_on_puts_the_entry_in_off_takes_it_out(cm):
    menu = Menu()
    s = FolderIconService(cm, menu)
    cm.services._services[NAME] = s
    cm.services.start_all()
    try:
        cm.services.set_enabled(NAME, True)
        assert wait_for(lambda: s.running) and menu.on
        cm.services.set_enabled(NAME, False)
        assert wait_for(lambda: not s.running) and not menu.on
    finally:
        cm.services.stop_all()


def test_quitting_cyanmanager_leaves_the_entry(cm):
    menu = Menu()
    s = FolderIconService(cm, menu)
    cm.services._services[NAME] = s
    cm.services.start_all()
    cm.services.set_enabled(NAME, True)
    assert wait_for(lambda: s.running)
    cm.services.stop_all()
    assert not s.running and menu.on


# ------------------------------------------------------------ the files

@pytest.fixture
def qt(monkeypatch, tmp_path):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture
def F(qt):
    from cyanmanager.platform.common.folder_icon import files
    return files


@pytest.fixture
def image(qt, tmp_path) -> Path:
    from PySide6.QtGui import QColor, QImage
    img = QImage(400, 200, QImage.Format_ARGB32)
    img.fill(QColor("orange"))
    path = tmp_path / "src.png"
    img.save(str(path))
    return path


def names(folder: Path) -> list[str]:
    return sorted(p.name for p in folder.iterdir())


def test_the_ico_has_every_size_as_png(F, image):
    data = F.ico_bytes(F.make_square(F.load_image(image)))
    reserved, kind, count = struct.unpack("<HHH", data[:6])
    assert (reserved, kind, count) == (0, 1, len(F.ICO_SIZES))
    sizes = []
    for i in range(count):
        w, h, _, _, planes, bpp, size, offset = struct.unpack("<BBBBHHII", data[6 + 16 * i: 22 + 16 * i])
        assert data[offset:offset + 8] == b"\x89PNG\r\n\x1a\n" and planes == 1 and bpp == 32
        sizes.append(w or 256)
    assert sizes == list(F.ICO_SIZES)


@pytest.mark.parametrize("target, expect", [
    ("linux", [".dir_info.ico", ".directory"]),
    ("windows", [".dir_info.ico", ".hidden", "desktop.ini"]),
    ("both", [".dir_info.ico", ".directory", ".hidden", "desktop.ini"]),
])
def test_set_icon_for_each_target(F, image, tmp_path, target, expect):
    folder, ops = tmp_path / "f", Ops()
    folder.mkdir()
    F.set_icon(folder, image, target, ops)
    assert names(folder) == expect
    assert F.detect_target(folder) == target
    if target != "linux":
        assert (folder / "desktop.ini").read_bytes().startswith(b"[.ShellClassInfo]\r\nIconResource=.dir_info.ico,0")
        assert ops.attrs[str(folder / "desktop.ini")] == F.HIDDEN | F.SYSTEM
        assert ops.attrs[str(folder)] == F.READONLY
        assert ops.attrs[str(folder / ".hidden")] == F.HIDDEN       # a dot does not hide it on Windows
    if target != "windows":
        assert (folder / ".directory").read_text() == "[Desktop Entry]\nIcon=./.dir_info.ico\n"
    assert ops.attrs[str(folder / ".dir_info.ico")] == F.HIDDEN and ops.notified


def test_switching_target_keeps_the_ico_and_moves_the_sides(F, image, tmp_path):
    folder, ops = tmp_path / "f", Ops()
    folder.mkdir()
    F.set_icon(folder, image, "both", ops)
    F.apply_target(folder, "linux", ops)
    assert names(folder) == [".dir_info.ico", ".directory"] and ops.attrs[str(folder)] == 0
    F.apply_target(folder, "windows", ops)
    assert names(folder) == [".dir_info.ico", ".hidden", "desktop.ini"]
    F.remove_icon(folder, ops)
    assert names(folder) == [] and F.detect_target(folder) is None


def test_existing_files_keep_their_other_lines(F, image, tmp_path):
    folder, ops = tmp_path / "f", Ops()
    folder.mkdir()
    F.write_ini(folder / "desktop.ini",
                "[.ShellClassInfo]\nLocalizedResourceName=Test\nIconResource=C:\\old.ico,0\n[ViewState]\nMode=\n",
                "utf-16")
    (folder / ".directory").write_text("[Dolphin]\nViewMode=1\n")
    F.set_icon(folder, image, "both", ops)
    text, enc = F.read_ini(folder / "desktop.ini")
    assert enc == "utf-16" and "C:\\old.ico" not in text
    assert text.startswith("[.ShellClassInfo]\r\nIconResource=.dir_info.ico,0\r\nLocalizedResourceName=Test")
    assert (folder / ".directory").read_text() == "[Dolphin]\nViewMode=1\n\n[Desktop Entry]\nIcon=./.dir_info.ico\n"
    F.remove_icon(folder, ops)
    assert "IconResource" not in F.read_ini(folder / "desktop.ini")[0]     # kept: other lines
    assert (folder / ".directory").read_text().startswith("[Dolphin]\nViewMode=1\n")
    assert not (folder / ".dir_info.ico").exists()


def test_an_old_windows_icon_counts_as_windows(F, tmp_path):
    folder = tmp_path / "f"
    folder.mkdir()
    (folder / "desktop.ini").write_text("[.ShellClassInfo]\r\nIconResource = C:\\SystemIcons\\E_Games.ico,0\r\n")
    assert F.detect_target(folder) == "windows" and F.has_custom_icon(folder)


def test_the_library_saves_under_a_free_name_and_refuses_what_is_not_an_image(F, image, tmp_path):
    lib = tmp_path / "lib"
    lib.mkdir()
    a = F.save_to_library(image.read_bytes(), lib, "my icon.png")
    b = F.save_to_library(image.read_bytes(), lib, "my icon.png")
    assert (a.name, b.name) == ("my icon.png", "my icon (1).png")
    with pytest.raises(ValueError):
        F.save_to_library(b"<html></html>", lib, "page.png")
    assert names(lib) == ["my icon (1).png", "my icon.png"]
    assert F.library_problem("") and F.library_problem(tmp_path / "nope") and not F.library_problem(lib)


def test_the_window_follows_the_folder_and_never_resizes(F, image, tmp_path):
    from cyanmanager.platform.common.folder_icon.app import FolderIconDialog
    folder, ops = tmp_path / "f", Ops(network=True)
    folder.mkdir()
    F.remember("target", "windows")
    dlg = FolderIconDialog(folder, ops)
    size = dlg.size()
    assert dlg.target() == "windows" and not dlg.btn_delete.isEnabled()
    dlg.slider.setValue(0)                              # no icon yet: only the default changes
    assert F.default_target() == "linux" and names(folder) == []
    F.set_icon(folder, image, dlg.target(), ops)
    dlg.applied("Icon set ✓")
    assert ops.allowed and dlg.state.text() == "Icon set ✓ · restart the file manager"
    assert dlg.btn_delete.isEnabled() and dlg.size() == size
    dlg.slider.setValue(1)                              # an icon: switches at once
    assert F.detect_target(folder) == "both"


def test_kde_menu_entry(tmp_path):
    from cyanmanager.platform.linux_kde.folder_icon import KdeFolderIconMenu, mount_fstype
    menu = KdeFolderIconMenu(tmp_path / "menus" / "x.desktop", python="/v env/bin/python")
    menu.install()
    text = menu.path.read_text()
    assert menu.installed() and menu.path.stat().st_mode & 0o111
    assert 'Exec="/v env/bin/python" -m cyanmanager.platform.linux_kde.folder_icon_window %f' in text
    assert "MimeType=inode/directory;" in text
    menu.remove()
    menu.remove()
    assert not menu.installed()
    assert mount_fstype(Path("/")) != ""


def test_windows_menu_command_is_windowless_when_it_can(tmp_path):
    from cyanmanager.platform.windows.folder_icon import command
    (tmp_path / "pythonw.exe").write_text("")
    assert command(str(tmp_path / "python.exe")) == \
        f'{tmp_path / "pythonw.exe"} -m cyanmanager.platform.windows.folder_icon_window "%1"'


def test_the_menu_entries_show_folder_icons_own_icon():
    from cyanmanager.platform.common.folder_icon import APP_ICON_ICO, APP_ICON_SVG
    from cyanmanager.platform.windows import folder_icon as win
    assert APP_ICON_SVG.is_file() and APP_ICON_ICO.read_bytes()[:4] == b"\x00\x00\x01\x00"
    assert win.ICON == str(APP_ICON_ICO)                     # Explorer reads no SVG


def test_windows_menu_is_on_a_folder_and_inside_one():
    from cyanmanager.platform.windows.folder_icon import BACKGROUND_KEY, KEY, KEYS, command, folder_arg
    assert KEYS == {KEY: "%1", BACKGROUND_KEY: "%V"}        # inside an open folder Explorer gives %V
    assert command("python.exe", "%V").endswith(' "%V"')
    assert folder_arg('F:"') == "F:\\" and folder_arg(r"F:\Ubisoft") == r"F:\Ubisoft"
