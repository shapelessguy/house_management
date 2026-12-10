"""Windows' volume symbol: ours (common/osd), shown on Windows' volume events, whoever changes
the volume; the events followed to the new default output. Windows' own parts faked: runs anywhere."""
import math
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
    """An output whose dB at each level is `curve`'s (a range down to -96 dB, as the SPDIF one)."""

    def __init__(self, level=0.5, muted=False, curve=lambda x: max(-96.0, 40 * math.log10(x)) if x > 0 else -96.0):
        self.level, self.muted, self.curve, self.log = level, muted, curve, []

    def GetMasterVolumeLevelScalar(self):
        return self.level

    def SetMasterVolumeLevelScalar(self, x, ctx):
        self.level = x
        self.log.append(("level", x, self.muted))

    def GetMasterVolumeLevel(self):
        return self.curve(self.level)

    def GetMute(self):
        return self.muted

    def SetMute(self, m, ctx):
        self.muted = bool(m)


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
        return SimpleNamespace(id=d, FriendlyName=d, EndpointVolume=outputs[d])

    def listen(sp, on_change):
        state["listening"][sp.id] = on_change
        return lambda: state["stopped"].append(sp.id)

    monkeypatch.setattr(winvol, "_speakers", speakers)
    monkeypatch.setattr(winvol, "_listen", listen)
    monkeypatch.setattr(winvol, "POLL_S", 0.02)
    osd = FakeOsd()
    v = winvol.WindowsVolume(osd=osd)
    state["outputs"] = outputs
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


# ------------------------------------------------------------------ the curve: Windows' own dB

def test_the_curve_is_what_windows_says_each_output_takes_off(win):
    v, osd, state = win
    sp = state["outputs"]["speakers"]
    assert v.decibels_at(0.1) == pytest.approx(-40, abs=0.1)
    assert v.decibels_at(0.5) == pytest.approx(40 * math.log10(0.5), abs=0.1)
    assert v.decibels_at(0.01) == pytest.approx(-80, abs=0.5)     # below 10%: it goes on
    assert v.decibels_at(1.0) == 0.0 and v.decibels_at(0) == float("-inf")
    assert all(muted for kind, x, muted in sp.log[:-1])            # read muted...
    assert sp.level == 0.3 and sp.muted is False                    # ...and left as it was
    n = len(sp.log)
    v.decibels_at(0.2)
    v._curve_now = None
    v.decibels_at(0.2)
    assert len(sp.log) == n                                         # read once per output
    state["outputs"]["headphones"].curve = lambda x: 20 * math.log10(x) if x > 0 else -65.25
    state["default"] = "headphones"
    v._curve_now = None
    assert v.decibels_at(0.1) == pytest.approx(-20, abs=0.1)       # each output its own


def test_reading_the_curve_shows_nothing(win):
    v, osd, state = win
    v.start_display()
    assert _wait(lambda: "speakers" in state["listening"])
    v.decibels_at(0.5)
    state["listening"]["speakers"](0.0, True)        # its events, as it is read
    assert osd.shown == []
    v._quiet_until = 0
    state["listening"]["speakers"](0.42, False)
    assert osd.shown == [(0.42, False)]
