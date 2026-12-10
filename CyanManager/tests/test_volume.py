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
    assert {"VOLUME_UP", "VOLUME_DOWN", "VOLUME_MUTE", "SET_VOLUME"} <= set(hk.actions)
    vol.start()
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
    vol.put_levels([-60, -30, -12, 0])
    assert cm.store.section("volume") == {"levels": [-60.0, -30.0, -12.0, 0.0]}
    assert vol.set(0.5) == 0.5 and PIPEWIRE(vol.backend.level()) == pytest.approx(-30, abs=0.01)
    assert vol.state()["step"] == 2 and vol.state()["steps"] == 4
    with pytest.raises(ValueError):
        vol.put_levels([-10, -20, 0])
    cm.store.put_section("volume", {"levels": "broken"})
    assert vol.levels().dbs == lv.evenly()                     # none that can be: the default ones


def test_volume_api(cm):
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


# ------------------------------------------------------------------ the map the volume runs on

def test_the_volume_runs_on_the_map_once_made(cm):
    vol = cm.services.get("Volume")
    b = vol.backend
    vol.put_levels([-36.12, -18.06, 0])
    assert vol.calibration()["map"] is None
    assert vol.go(2) == 2 and b.level() == pytest.approx(0.5, abs=0.001)      # no map: from the levels
    cal = vol.make_map()
    assert cal["map"]["os"] == [pytest.approx(25, abs=0.01), pytest.approx(50, abs=0.01), 100.0] and not cal["map"]["stale"]
    assert cm.store.section("volume")["map"]["linux"]["levels"] == [-36.12, -18.06, 0.0]
    vol.put_levels([-60, -40, -20, 0])                   # the levels change: the volume keeps the map
    cal = vol.calibration()
    assert cal["map"]["stale"] and cal["steps"] == 3 and len(cal["levels"]) == 4
    assert vol.go(2) == 2 and b.level() == pytest.approx(0.5, abs=0.001)
    assert vol.state()["steps"] == 3
    cal = vol.make_map()                                 # made anew: the new levels
    assert not cal["map"]["stale"] and cal["steps"] == 4
    assert vol.go(2) == 2 and PIPEWIRE(b.level()) == pytest.approx(-40, abs=0.01)


def test_the_map_reads_the_level_off_the_os(cm):
    vol = cm.services.get("Volume")
    b = vol.backend
    vol.put_levels([-36.12, -18.06, 0])
    vol.make_map()
    b.set_level(0.4)                                      # set elsewhere: between 25% and 50%
    assert vol.current() == 2 and vol.up() == 2
    b.set_level(0.4)
    assert vol.down() == 1
    b.set_level(0.1)                                      # below half of level 1's
    assert vol.current() == 0


def test_a_broken_map_is_not_run_on(cm):
    vol = cm.services.get("Volume")
    vol.put_levels([-36.12, -18.06, 0])
    for bad in ({"levels": [-36.12, -18.06, 0], "os": [0.5, 0.25, 1]}, {"levels": [-36.12, 0], "os": [0.5]}, "x"):
        cm.store.put_section("volume", {"levels": [-36.12, -18.06, 0], "map": {"linux": bad}})
        assert vol.calibration()["map"] is None and vol.os_map().count == 3


def test_make_map_api(cm):
    c = TestClient(create_app(cm))
    r = c.post("/api/volume/levels/map")
    assert r.status_code == 200 and len(r.json()["map"]["os"]) == 20 and r.json()["map"]["stale"] is False
