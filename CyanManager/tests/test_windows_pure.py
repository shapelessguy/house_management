"""The Windows backend's pure parts, runnable on any OS (the rest needs Windows itself)."""
import ast
import struct
import zlib
from pathlib import Path

from cyanmanager.core.models import Rect
from cyanmanager.platform.common.displays import display_id
from cyanmanager.platform.common.png import bgra_to_rgba, encode_rgba
from cyanmanager.platform.common.rules import WindowsRules
from cyanmanager.platform.windows import edid
from cyanmanager.platform.windows.geometry import Screen, screen_at

DATA = Path(__file__).parent / "data"
WIN = Path(__file__).resolve().parent.parent / "cyanmanager" / "platform" / "windows"


def test_every_windows_module_is_valid_python():
    for p in WIN.glob("*.py"):
        ast.parse(p.read_text(encoding="utf-8"), str(p))


def test_a_screen_has_the_id_kde_gives_it():
    hkc = edid.parse((DATA / "edid-DP-4.bin").read_bytes())
    assert hkc.manufacturer == "HKC OVERSEAS LIMITED" and hkc.model == "24N1A"
    assert display_id(hkc.manufacturer, hkc.model, hkc.serial, "") == "hkc-overseas-limited-24n1a-0000000000001"
    tv = edid.parse((DATA / "edid-HDMI-A-3.bin").read_bytes())
    assert display_id(tv.manufacturer, tv.model, tv.serial, "") == "hisense-electric-co-ltd-hisense-1735156332"
    assert edid.parse(b"\x00" * 128) is None


def test_a_scaled_screen_in_logical_pixels():
    tv = Screen(Rect(3840, 0, 3840, 2160), 1.5)
    assert tv.logical == Rect(3840, 0, 2560, 1440)
    w = Rect(3840 + 300, 150, 1500, 900)                    # physical
    assert tv.to_logical(w) == Rect(3840 + 200, 100, 1000, 600)
    assert tv.to_physical(tv.to_logical(w)) == w
    # a scaled screen first: logical 0..2560, the next screen still at its physical 3840
    first, nxt = Screen(Rect(0, 0, 3840, 2160), 1.5), Screen(Rect(3840, 0, 1920, 1080), 1.0)
    assert screen_at([first, nxt], Rect(100, 100, 100, 100)) is first
    assert screen_at([first, nxt], Rect(3700, 100, 100, 100)) is nxt      # in the gap: the nearest
    assert screen_at([first, nxt], Rect(4000, 100, 100, 100)) is nxt


def test_windows_names_programs_without_case_or_exe():
    r = WindowsRules()
    assert r.base_name("C:\\Program Files\\X\\Foo.EXE") == "foo" and r.base_name("C:/a/b.py") == "b.py"
    assert r.same_path("c:/x/Y.exe", "C:\\X\\y.exe") and r.is_absolute("C:/x") and not r.is_absolute("x")
    assert r.entry_command("C:\\a.exe") == ["C:\\a.exe"] and r.entry_command("") == []


def test_png():
    png = encode_rgba(2, 1, bgra_to_rgba(bytes([255, 0, 0, 255, 0, 0, 255, 128]), premultiplied=True))
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    w, h = struct.unpack(">II", png[16:24])
    idat = png[png.index(b"IDAT") + 4:png.index(b"IEND") - 8]
    assert (w, h) == (2, 1) and zlib.decompress(idat) == bytes([0, 0, 0, 255, 255, 255, 0, 0, 128])


def test_shortcut_program():
    from cyanmanager.platform.windows.catalog import shortcut_program
    code = r"C:\Users\me\AppData\Local\Programs\Microsoft VS Code\Code.exe"
    assert shortcut_program(code) == code
    assert shortcut_program(r"C:\Program Files\Google\Chrome\Application\chrome_proxy.exe") == ""
    assert shortcut_program("") == "" and shortcut_program("notepad.exe") == ""
    assert shortcut_program(r"C:\x\readme.txt") == ""


def test_the_windows_tools_ship_with_the_code():
    """What the services run on Windows comes with a clone: nothing to copy from anywhere."""
    from pathlib import Path
    import cyanmanager.platform.windows as win
    tools = Path(win.__file__).parent / "tools"
    for exe in ("MultiMonitorTool/MultiMonitorTool.exe", "Timer/Timer.exe", "Timer/Timer.dll",
                "Timer/Timer.runtimeconfig.json", "CyanLauncherManager/CyanLauncherManager.exe"):
        assert (tools / exe).is_file(), exe


def test_programs_are_found_in_every_tools_folder(tmp_path):
    from cyanmanager.platform.common.programs import Programs
    installed, shipped = tmp_path / "tools", tmp_path / "shipped"
    (shipped / "Timer").mkdir(parents=True)
    (shipped / "Timer" / "timer").write_text("")
    (shipped / "Timer" / "timer").chmod(0o755)
    p = Programs([installed, shipped])                # the first one not even there yet
    assert p.find("timer") == str(shipped / "Timer" / "timer") and p.find("nothing") is None
    assert p.tools == installed                       # where installers put theirs
