"""Windows' volume symbol: ours (common/osd), shown on Windows' volume events, whoever changes
the volume; the events followed to the new default output. Windows' own parts faked: runs anywhere."""
import time
from types import SimpleNamespace

import pytest

from cyanmanager.platform.windows import volume as winvol


class FakeOsd:
    def __init__(self):
        self.shown, self.running = [], False

    def start(self):
        self.running = True

    def stop(self):
        self.running = False

    def show(self, level, muted):
        self.shown.append((level, muted))


class FakeEndpoint:
    def __init__(self, level=0.5, muted=False):
        self.level, self.muted = level, muted

    def GetMasterVolumeLevelScalar(self):
        return self.level

    def GetMute(self):
        return self.muted


def _wait(cond, s=5.0):
    end = time.monotonic() + s
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.01)
    return False


@pytest.fixture
def win(monkeypatch):
    outputs = {"speakers": FakeEndpoint(0.3), "headphones": FakeEndpoint(0.7, False)}
    state = {"default": "speakers", "listening": {}, "stopped": []}

    def speakers():
        d = state["default"]
        return SimpleNamespace(id=d, EndpointVolume=outputs[d])

    def listen(sp, on_change):
        state["listening"][sp.id] = on_change
        return lambda: state["stopped"].append(sp.id)

    monkeypatch.setattr(winvol, "_speakers", speakers)
    monkeypatch.setattr(winvol, "_listen", listen)
    monkeypatch.setattr(winvol, "POLL_S", 0.02)
    osd = FakeOsd()
    v = winvol.WindowsVolume(osd=osd)
    yield v, osd, state
    v.stop_display()


def test_a_change_made_elsewhere_shows_the_symbol(win):
    v, osd, state = win
    v.start_display()
    assert osd.running and _wait(lambda: "speakers" in state["listening"])
    assert osd.shown == []                              # nothing at start
    state["listening"]["speakers"](0.42, False)         # Windows' slider, an application
    state["listening"]["speakers"](0.42, False)         # a channel's own volume: same level
    assert osd.shown == [(0.42, False)]
    state["listening"]["speakers"](0.42, True)
    assert osd.shown[-1] == (0.42, True)


def test_a_new_default_output_is_followed(win):
    v, osd, state = win
    v.start_display()
    assert _wait(lambda: "speakers" in state["listening"])
    state["default"] = "headphones"
    assert _wait(lambda: "headphones" in state["listening"])
    assert state["stopped"] == ["speakers"]
    assert _wait(lambda: osd.shown == [(0.7, False)])   # the new output's volume, shown


def test_stopping_stops_listening(win):
    v, osd, state = win
    v.start_display()
    assert _wait(lambda: "speakers" in state["listening"])
    v.stop_display()
    assert state["stopped"] == ["speakers"] and not osd.running


def test_failures_do_not_stop_the_watcher(win, monkeypatch):
    v, osd, state = win
    calls = []

    def broken():
        calls.append(1)
        raise OSError("no output")

    monkeypatch.setattr(winvol, "_speakers", broken)
    v.start_display()
    assert _wait(lambda: len(calls) >= 3)               # it keeps looking


def test_a_change_goes_to_the_volume_service_when_it_listens(win):
    v, osd, state = win
    got = []
    v.on_change = lambda level, muted: got.append((level, muted))
    v.start_display()
    assert _wait(lambda: "speakers" in state["listening"])
    state["listening"]["speakers"](0.42, False)
    assert got == [(0.42, False)] and osd.shown == []           # the service shows it, on its scale
