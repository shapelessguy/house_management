import pytest
from fastapi.testclient import TestClient

from cyanmanager.api.server import create_app
from cyanmanager.services.volume import step
from cyanmanager.services.volume.service import TICKS


def test_steps_follow_the_old_curve():
    assert TICKS[:13] == list(range(13)) and TICKS[-1] == 100
    assert step(0.0, +1) == 0.01
    assert step(0.12, +1) == 0.14
    assert step(0.20, +1) == 0.22
    assert step(0.36, +1) == 0.38
    assert step(0.97, +1) == 1.0
    assert step(1.0, +1) == 1.0
    assert step(0.14, -1) == 0.12
    assert step(0.55, -1) == 0.50
    assert step(0.0, -1) == 0.0
    assert step(1.3, -1) == 0.95      # above 100%: back on the curve


def test_actions_mute_at_zero_and_show(cm):
    vol = cm.services.get("Volume")
    b = vol.backend
    hk = cm.services.get("Hotkeys")
    assert {"VOLUME_UP", "VOLUME_DOWN", "VOLUME_MUTE", "SET_VOLUME"} <= set(hk.actions)
    vol.start()
    hk.run("SET_VOLUME", {"volume_level": "0.01"})
    hk.run("VOLUME_DOWN")
    assert b.level() == 0 and b.muted()
    hk.run("VOLUME_UP")
    assert b.level() == 0.01 and not b.muted()
    hk.run("VOLUME_MUTE")
    assert b.muted() and b.shown[-1] == (0.01, True)
    vol.stop()
    assert not b.displaying


def test_volume_api(cm):
    client = TestClient(create_app(cm))
    r = client.put("/api/volume", json={"level": 0.5})
    assert r.status_code == 200 and r.json()["level"] == 0.5 and r.json()["device"] == "SPDIF-Out"
    assert client.put("/api/volume", json={"muted": True}).json()["muted"] is True


def test_audio_output_by_part_of_its_name(cm):
    vol = cm.services.get("Volume")
    hk = cm.services.get("Hotkeys")
    vol.start()
    hk.run("AUDIO_OUTPUT", {"device": "soundcore"})
    assert vol.backend.device() == "Soundcore Life Q30" and vol.backend.shown
    hk.run("AUDIO_OUTPUT", {"device": "SPDIF"})
    assert [o["default"] for o in vol.outputs()] == [True, False]
    with pytest.raises(ValueError):
        vol.set_output("nothing like it")
    c = TestClient(create_app(cm))
    assert c.put("/api/volume", json={"output": "q30"}).json()["device"] == "Soundcore Life Q30"
    assert c.put("/api/volume", json={"output": "nope"}).status_code == 400
