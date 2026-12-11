import math

import pytest
from fastapi.testclient import TestClient

from cyanmanager.api.server import create_app
from cyanmanager.services.volume import levels as lv

PIPEWIRE = lambda x: 60 * math.log10(x) if x > 0 else float("-inf")    # noqa: E731  the fake's curve


def even_db(n: int) -> float:
    return lv.evenly()[n - 1]


# ------------------------------------------------------------------ the levels, pure

def test_evenly_spaced_by_default():
    d = lv.evenly()
    assert len(d) == 20 and d[0] == -50.0 and d[-1] == 0.0
    assert all(b - a == pytest.approx(50 / 19, abs=0.01) for a, b in zip(d, d[1:]))


def test_levels_as_the_profile_may_keep_them():
    assert lv.check([-40, -20, 0]) == [-40.0, -20.0, 0.0]
    for bad in ([-10, -20, 0], [-10, -10], [-200, 0], [-10, 3], [0], "x", [-10, "a"], [-10, float("nan")]):
        with pytest.raises(ValueError):
            lv.check(bad)
    with pytest.raises(ValueError):
        lv.check([-50 + i * 0.4 for i in range(101)])


def test_resample_keeps_the_curve():
    d = [-60.0, -30.0, -10.0, 0.0]
    assert lv.resample(d, 4) == d
    r = lv.resample(d, 7)
    assert len(r) == 7 and r[0] == -60.0 and r[-1] == 0.0 and r[2] == -30.0 and r[4] == -10.0
    assert lv.resample(r, 4) == d


def test_nearest_above_below():
    L = lv.Levels([-40.0, -20.0, -10.0, 0.0])
    assert L.nearest(float("-inf")) == 0 and L.nearest(-60) == 0 and L.nearest(-43) == 1
    assert L.nearest(-14) == 3 and L.nearest(-16) == 2 and L.nearest(0) == 4
    assert L.above(-30) == 2 and L.above(-20) == 3 and L.above(0) == 4 and L.above(float("-inf")) == 1
    assert L.below(-30) == 1 and L.below(-20) == 1 and L.below(-40) == 0 and L.below(5) == 4
    assert [L.of_fraction(x) for x in (0, 0.1, 0.5, 1, 7)] == [0, 0, 2, 4, 4]


def test_os_level_is_where_the_os_curve_has_that_db():
    for db in (-50, -18.06, -3, 0):
        assert PIPEWIRE(lv.os_level(db, PIPEWIRE)) == pytest.approx(db, abs=0.001)
    assert lv.os_level(float("-inf"), PIPEWIRE) == 0.0
    assert lv.os_level(-18.06, PIPEWIRE) == pytest.approx(0.5, abs=0.001)


# ------------------------------------------------------------------ the service

def test_keys_go_a_level_at_a_time_mute_at_zero_and_show(cm):
    vol = cm.services.get("Volume")
    b, hk = vol.backend, cm.hotkeys
    vol.start()
    assert {"VOLUME_UP", "VOLUME_DOWN", "VOLUME_MUTE", "SET_VOLUME"} <= set(hk.actions)
    hk.run("SET_VOLUME", {"volume_level": "0.05"})             # 1 of 20
    assert PIPEWIRE(b.level()) == pytest.approx(even_db(1), abs=0.01) and b.shown[-1] == (0.05, False, "1")
    hk.run("VOLUME_DOWN")
    assert b.level() == 0 and b.muted() and b.shown[-1] == (0.0, True, "0")
    hk.run("VOLUME_UP")
    assert PIPEWIRE(b.level()) == pytest.approx(even_db(1), abs=0.01) and not b.muted()
    hk.run("VOLUME_UP")
    assert vol.current() == 2 and b.shown[-1] == (0.1, False, "2")
    hk.run("VOLUME_MUTE")
    assert b.muted() and b.shown[-1] == (0.1, True, "2")
    vol.stop()
    assert not b.displaying and b.on_change is None


def test_between_two_levels_the_keys_go_to_the_next_one(cm):
    vol = cm.services.get("Volume")
    b = vol.backend
    b.set_level(lv.os_level(-30.0, PIPEWIRE))                   # set elsewhere: between 8 and 9
    assert vol.up() == 9
    b.set_level(lv.os_level(-30.0, PIPEWIRE))
    assert vol.down() == 8
    vol.go(20)
    assert vol.up() == 20 and b.level() == pytest.approx(1.0)


def test_a_change_made_elsewhere_shows_the_nearest_level(cm):
    vol = cm.services.get("Volume")
    b = vol.backend
    vol.start()
    b.on_change(0.5, False)                                    # PipeWire's 50%: -18.06 dB
    assert b.shown[-1] == (13 / 20, False, "13")
    vol.stop()


def test_the_profile_s_levels(cm):
    vol = cm.services.get("Volume")
    vol.start()
    vol.put_levels([-60, -30, -12, 0])
    assert cm.store.section("volume") == {"levels": [-60.0, -30.0, -12.0, 0.0]}
    assert vol.set(0.5) == 0.5 and PIPEWIRE(vol.backend.level()) == pytest.approx(-30, abs=0.01)
    assert vol.state()["step"] == 2 and vol.state()["steps"] == 4
    with pytest.raises(ValueError):
        vol.put_levels([-10, -20, 0])
    cm.store.put_section("volume", {"levels": "broken"})
    assert vol.levels().dbs == lv.evenly()                     # none that can be: the default ones


def test_volume_api(cm):
    cm.services.get("Volume").start()
    client = TestClient(create_app(cm))
    r = client.put("/api/volume", json={"level": 0.5})
    assert r.status_code == 200 and r.json()["level"] == 0.5 and r.json()["step"] == 10 and r.json()["device"] == "SPDIF-Out"
    assert client.put("/api/volume", json={"step": 3}).json()["step"] == 3
    assert client.put("/api/volume", json={"muted": True}).json()["muted"] is True


def test_calibration_api(cm):
    c = TestClient(create_app(cm))
    cal = c.get("/api/volume/levels").json()
    assert cal["levels"] == lv.evenly() and cal["os_name"] == "linux" and len(cal["os"]) == 20
    assert cal["os"][-1] == 100.0 and cal["os"][12] == pytest.approx(49.4, abs=0.1)
    assert c.put("/api/volume/levels", json={"levels": [-5, -10, 0]}).status_code == 400
    cal = c.put("/api/volume/levels", json={"levels": [-36.12, -18.06, 0]}).json()
    assert cal["os"] == [pytest.approx(25, abs=0.01), pytest.approx(50, abs=0.01), 100.0]
    sound = cm.platform.backends["Sound"]
    before = len(sound.played)
    vol = cm.services.get("Volume")
    vol.backend.set_muted(True)
    r = c.post("/api/volume/levels/try", json={"db": -18.06, "level": 2})
    assert r.status_code == 200 and r.json()["os"] == pytest.approx(50, abs=0.01)
    assert len(sound.played) == before + 1 and sound.played[-1][0] == "wav"
    assert not vol.backend.muted() and vol.current() == 2
    assert c.post("/api/volume/levels/try", json={"db": 4}).status_code == 400


def test_audio_output_by_part_of_its_name(cm):
    vol = cm.services.get("Volume")
    hk = cm.hotkeys
    vol.start()
    hk.run("AUDIO_OUTPUT", {"device": "soundcore"})
    assert vol.backend.device() == "Soundcore Life Q30" and vol.backend.shown
    hk.run("AUDIO_OUTPUT", {"device": "SPDIF"})
    assert [o["default"] for o in vol.outputs()] == [True, False]
    with pytest.raises(ValueError):
        vol.set_output("nothing like it")
    c = TestClient(create_app(cm))
    assert c.put("/api/volume", json={"output": "q30"}).json()["device"] == "Soundcore Life Q30"
    assert c.put("/api/volume", json={"output": "spdif"}).json()["device"] == "SPDIF-Out"     # by its id
    assert c.put("/api/volume", json={"output": "nope"}).status_code == 400


# ------------------------------------------------------------------ the OS's levels: worked out, not kept

def test_only_the_levels_are_kept_each_os_works_out_its_own(cm):
    vol = cm.services.get("Volume")
    b = vol.backend
    vol.start()
    cal = vol.put_levels([-36.12, -18.06, 0])
    assert cm.store.section("volume") == {"levels": [-36.12, -18.06, 0.0]}
    assert cal["os"] == [pytest.approx(25, abs=0.01), pytest.approx(50, abs=0.01), 100.0]
    assert vol.go(2) == 2 and b.level() == pytest.approx(0.5, abs=0.001)
    vol.put_levels([-60, -40, -20, 0])                    # changed: the volume follows at once
    assert vol.state()["steps"] == 4
    assert vol.go(2) == 2 and PIPEWIRE(b.level()) == pytest.approx(-40, abs=0.01)


def test_an_old_map_in_the_profile_is_dropped(cm):
    vol = cm.services.get("Volume")
    cm.store.put_section("volume", {"levels": [-36.12, -18.06, 0], "map": {"linux": {"levels": [-1, 0], "os": [0.9, 1]}}})
    assert vol.os_map().count == 3 and vol.go(2) == 2 and vol.backend.level() == pytest.approx(0.5, abs=0.001)
    vol.put_levels([-36.12, -18.06, 0])
    assert cm.store.section("volume") == {"levels": [-36.12, -18.06, 0.0]}


def test_the_os_s_level_now_is_read_as_the_nearest_level(cm):
    vol = cm.services.get("Volume")
    b = vol.backend
    vol.put_levels([-36.12, -18.06, 0])
    b.set_level(0.4)                                      # set elsewhere: between 25% and 50%
    assert vol.current() == 2 and vol.up() == 2
    b.set_level(0.4)
    assert vol.down() == 1
    b.set_level(0.1)                                      # below half of level 1's
    assert vol.current() == 0


# ------------------------------------------------------------------ the service off: the OS's own volume

def test_off_the_volume_keys_go_to_the_os(cm):
    from cyanmanager.core.hotkeys import STOPPED
    vol, hk = cm.services.get("Volume"), cm.hotkeys
    assert vol.actions_off() == ("VOLUME_UP", "VOLUME_DOWN", "VOLUME_MUTE")
    assert not {"VOLUME_UP", "VOLUME_DOWN", "VOLUME_MUTE"} & set(hk.actions)        # not grabbed
    assert {"SET_VOLUME", "AUDIO_OUTPUT"} <= set(hk.actions)
    from cyanmanager.core.hotkeys import Binding
    up = Binding(keys="VolumeUp", action="VOLUME_UP")
    assert hk.status(up) == (STOPPED, "the Volume service is off: the keys go to the system")
    vol.start()
    assert {"VOLUME_UP", "VOLUME_DOWN", "VOLUME_MUTE"} <= set(hk.actions) and vol.actions_off() == ()
    vol.stop()
    assert "VOLUME_UP" not in hk.actions


def test_off_set_volume_is_the_os_s_own(cm):
    vol, hk = cm.services.get("Volume"), cm.hotkeys
    b = vol.backend
    hk.run("SET_VOLUME", {"volume_level": "0.37"})
    assert b.level() == 0.37 and not b.muted() and b.shown == []        # no levels, no symbol
    assert vol.set(0) == 0 and b.muted()
    assert vol.set(0.5) == 0.5 and not b.muted()
    c = TestClient(create_app(cm))
    st = c.get("/api/volume").json()
    assert st["level"] == 0.5 and st["step"] is None and st["steps"] is None and st["running"] is False
    assert c.put("/api/volume", json={"step": 3}).status_code == 400
    assert c.get("/api/volume/levels").json()["running"] is False


def test_stopping_the_service_lets_the_keys_go_and_starting_grabs_them(cm):
    """Not only fewer actions: the hotkeys let go of the keys though no binding changed."""
    import time
    from cyanmanager.core.hotkeys import Binding
    vol, hk = cm.services.get("Volume"), cm.hotkeys
    backend = cm.platform.hotkeys
    hk.put_bindings([Binding(keys="VolumeUp", action="VOLUME_UP"), Binding(keys="Ctrl+Alt+Num6", action="SET_VOLUME",
                                                                             args={"volume_level": 0.5})])
    hk.start()
    try:
        def held():
            return sorted(backend.held.values())

        def wait(cond):
            end = time.monotonic() + 5
            while time.monotonic() < end and not cond():
                time.sleep(0.01)
            return cond()
        assert wait(lambda: held() == ["Ctrl+Alt+Num6"])          # Volume off: VolumeUp is the system's
        vol.start()
        assert wait(lambda: held() == ["Ctrl+Alt+Num6", "VolumeUp"])
        vol.stop()
        assert wait(lambda: held() == ["Ctrl+Alt+Num6"])
    finally:
        hk.stop()
