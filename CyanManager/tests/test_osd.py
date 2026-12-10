"""The volume symbol's program starts anew when the screens change (it keeps the scale it
started with): on its own signal, or on OsdProcess's slower look at the layout."""
import time

import pytest

pytest.importorskip("PySide6")

from cyanmanager.platform.common.osd import OsdProcess

OFFSCREEN = {"QT_QPA_PLATFORM": "offscreen"}


def _wait(cond, s=10.0):
    end = time.monotonic() + s
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.05)
    return False


def test_a_new_layout_starts_it_anew():
    layout = ["one screen"]
    osd = OsdProcess(env=OFFSCREEN, layout=lambda: layout[0], poll_s=0.1)
    osd.start()
    try:
        first = osd._proc
        time.sleep(0.4)
        assert osd._proc is first                       # same layout: left alone
        layout[0] = "the TV too"
        assert _wait(lambda: osd._proc is not first)
        assert _wait(lambda: first.poll() is not None)
        osd.show(0.5, False)                            # the new one takes what to show
        assert osd._proc.poll() is None
    finally:
        osd.stop()
    assert first.poll() is not None


def test_it_quitting_on_its_own_starts_it_anew():
    osd = OsdProcess(env=OFFSCREEN)
    osd.start()
    try:
        first = osd._proc
        time.sleep(0.3)
        first.stdin.close()             # it quits with 0, as on a screen change
        assert _wait(lambda: osd._proc is not first and osd._proc.poll() is None)
    finally:
        osd.stop()


def test_stopped_it_stays_stopped():
    osd = OsdProcess(env=OFFSCREEN, layout=lambda: "x", poll_s=0.1)
    osd.start()
    p = osd._proc
    osd.stop()
    time.sleep(0.4)
    assert p.poll() is not None and osd._proc is None


def test_the_program_quits_once_the_screens_settle(monkeypatch):
    from PySide6.QtWidgets import QApplication
    from cyanmanager.platform.common.osd import __main__ as prog
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(prog, "SETTLE_MS", 50)
    quit = []
    monkeypatch.setattr(app, "quit", lambda: quit.append(1), raising=False)
    prog.quit_on_new_layout(app)
    app.primaryScreen().geometryChanged.emit(app.primaryScreen().geometry())
    end = time.monotonic() + 2
    while not quit and time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)
    assert quit


def test_it_shows_a_number_of_its_own():
    """The Volume service's level (7 of 20), not the meter's %."""
    osd = OsdProcess(env=OFFSCREEN)
    osd.start()
    try:
        osd.show(0.35, False, "7")
        osd.show(0.0, True, "0")
        time.sleep(0.5)
        assert osd._proc.poll() is None
    finally:
        osd.stop()
