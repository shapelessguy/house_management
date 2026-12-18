"""The services brought over from the old CyanManager, on the fake platform."""
import asyncio
import base64
import hashlib
import time
import subprocess
import shutil
import re
import os
import math
import sys

import pytest
from fastapi.testclient import TestClient

from cyanmanager.api.server import create_app
from cyanmanager.services.power.service import in_window
from cyanmanager.services.lights.service import parse_color
from cyanmanager.platform.common.keynames import split_chord


def wait_for(cond, timeout=3.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


def test_every_service_is_registered(cm):
    names = {s.name for s in cm.services.all()}
    assert "Devices" not in names              # the core's: cm.devices
    assert {"Volume", "CyanHouse", "Lights", "Desk", "Power", "Audio Stream", "STT",
            "Docling", "Clef-flash", "API Server", "Timer"} <= names


def test_settings_have_defaults_and_are_checked(cm):
    s = cm.services.settings("Power")
    assert s["Idle from"] == "02:00" and s["When idle"] == "Nothing"
    cm.services.set_settings("Power", {"Idle from": "1:5", "When idle": "Sleep"})
    s = cm.services.settings("Power")
    assert s["Idle from"] == "01:05" and s["When idle"] == "Sleep"
    with pytest.raises(ValueError):
        cm.services.set_settings("Power", {"Idle from": "25:00"})
    with pytest.raises(ValueError):
        cm.services.set_settings("Power", {"When idle": "Explode"})
    with pytest.raises(ValueError):
        cm.services.set_settings("Clef-flash", {"Quantization": "Q2"})
    with pytest.raises(ValueError):
        cm.services.set_settings("Power", {"nope": 1})
    c = TestClient(create_app(cm))
    rows = c.put("/api/services/Power/settings", json={"When idle": "Nothing"}).json()
    power = next(r for r in rows if r["name"] == "Power")
    assert {x["name"]: x["value"] for x in power["settings"]}["When idle"] == "Nothing"
    assert c.put("/api/services/Power/settings", json={"x": 1}).status_code == 400


def test_devices_numbers_and_roles(cm):
    c = TestClient(create_app(cm))
    dev = c.get("/api/devices").json()
    a, b = [s["id"] for s in dev["screens"]]
    assert {o["name"] for o in dev["audio"]} == {"SPDIF-Out", "Soundcore Life Q30"}
    c.put(f"/api/devices/screens/{a}", json={"number": 1})
    dev = c.put(f"/api/devices/screens/{b}", json={"number": 1}).json()        # b takes 1, a gets b's none
    assert {s["id"]: s["number"] for s in dev["screens"]} == {a: None, b: 1}
    c.put(f"/api/devices/screens/{a}", json={"number": 2})
    cm.services.run_action("PRIMARY_SCREEN_2")
    assert [d.id for d in cm.displays() if d.primary] == [a]
    cm.services.run_action("PRIMARY_SCREEN_1")
    assert [d.id for d in cm.displays() if d.primary] == [b]
    assert c.put(f"/api/devices/screens/{a}", json={"number": 0}).status_code == 400
    assert c.put("/api/devices/screens/nope", json={"number": 1}).status_code == 404

    c.put("/api/devices/audio/spdif", json={"role": "speakers"})
    c.put("/api/devices/audio/bt", json={"role": "headphones"})
    assert cm.devices.output_role() == "speakers"
    cm.services.run_action("HEADPHONES")
    assert cm.devices.output_role() == "headphones"
    dev = c.put("/api/devices/audio/spdif", json={"role": "headphones"}).json()   # swapped
    assert {o["id"]: o["role"] for o in dev["audio"]} == {"spdif": "headphones", "bt": "speakers"}
    assert c.put("/api/devices/audio/bt", json={"role": "tv"}).status_code == 400


def test_devices_remember_what_is_not_connected(cm):
    cm.devices.set_audio_role("bt", "headphones")
    del cm.platform.audio._outputs["bt"]
    gone = next(o for o in cm.devices.audio() if o["id"] == "bt")
    assert gone == {"id": "bt", "name": "Soundcore Life Q30", "default": False, "connected": False,
                    "role": "headphones"}
    with pytest.raises(ValueError):
        cm.services.run_action("HEADPHONES")


def test_devices_take_over_the_old_devices_settings(cm):
    a = cm.displays()[1]
    cm.store.set_service("Devices", enabled=True, settings={"Speakers": "spdif", "Screen 1": a.connector})
    assert {o["id"]: o["role"] for o in cm.devices.audio()}["spdif"] == "speakers"
    assert {s["id"]: s["number"] for s in cm.devices.screens()}[a.id] == 1
    assert cm.store.section("devices")["audio"]["linux"]["spdif"]["role"] == "speakers"
    assert "Devices" not in cm.store.get_services()


def test_devices_keep_each_oss_outputs_apart(cm):
    """An output's id is its OS's own: the other OS's are kept, never shown, swapped or matched."""
    win = {"{0.0.0.00000000}.{abc}": {"name": "Headphones (Soundcore Life Q30)", "role": "headphones"}}
    cm.store.put_section("devices", {"audio": {"windows": win}})
    assert {o["id"] for o in cm.devices.audio()} == {"spdif", "bt"}             # the Linux ones only
    cm.devices.set_audio_role("bt", "headphones")                               # no swap with Windows'
    saved = cm.store.section("devices")["audio"]
    assert saved["windows"] == win and saved["linux"]["bt"]["role"] == "headphones"
    cm.devices.set_roles(["speakers"])                                          # gone on every OS
    assert cm.store.section("devices")["audio"] == {}


def test_devices_take_over_the_one_list_of_outputs(cm):
    """Before, the outputs were one list: the OS that reads it first wrote it, and keeps it."""
    cm.store.put_section("devices", {"audio": {"bt": {"name": "Soundcore Life Q30", "role": "headphones"}}})
    assert {o["id"]: o["role"] for o in cm.devices.audio()}["bt"] == "headphones"
    assert cm.store.section("devices")["audio"] == {
        "linux": {"bt": {"name": "Soundcore Life Q30", "role": "headphones"}}}


def test_cyanhouse_queues_commands(cm, monkeypatch):
    (cm.platform.config_dir / ".env").write_text("CYANHOUSE_URL=http://house/\nINSTANCE_ID=pc\nINSTANCE_TOKEN=t\n")
    sent = []

    class R:
        status_code = 200

        def raise_for_status(self):
            pass
    monkeypatch.setattr("cyanmanager.services.cyanhouse.service.requests.post",
                        lambda url, json, auth, timeout: sent.append((url, json, auth)) or R())
    house = cm.services.get("CyanHouse")
    assert house.available is None
    house.start()
    try:
        cm.services.run_action("TOP_HEART")
        cm.services.run_action("CYANHOUSE", {"topic": "strips", "command": "cyan"})
        assert wait_for(lambda: len(sent) == 2)
        assert sent[0] == ("http://house/api/controls/room/top", {"command": "heart"}, ("pc", "t"))
        assert sent[1][1] == {"command": "cyan"}
    finally:
        house.stop()


def test_screens_off_as_the_old_cyanmanager(cm, monkeypatch):
    """The old order; the second between the ceiling light's two commands is a second at the
    light (each command sent when its turn comes, not queued behind the others); and the lights
    follow the screens when a key wakes them (the OS keeps that key: no hotkey runs)."""
    (cm.platform.config_dir / ".env").write_text("CYANHOUSE_URL=http://house/\nINSTANCE_ID=pc\nINSTANCE_TOKEN=t\n")
    import time as _t
    steps = []

    class R:
        status_code = 200

        def raise_for_status(self):
            pass

    def post(url, json, auth, timeout):
        _t.sleep(0.3)                                    # a slow CyanHouse
        steps.append((url.rsplit("/", 1)[1] + " " + json["command"], _t.monotonic()))
        return R()
    monkeypatch.setattr("cyanmanager.services.cyanhouse.service.requests.post", post)
    power = cm.services.get("Power")
    screens = power.backend.monitors
    monkeypatch.setattr(power.backend, "monitors",
                        lambda on, c=None: (steps.append((f"screens {on}", _t.monotonic())), screens(on, c)))
    house = cm.services.get("CyanHouse")
    house.start()
    power._running = True                                # (as when the service runs)
    try:
        power.monitors_off()
        assert [n for n, _ in steps] == ["strips off", "screens False", "top heart", "top rgb"]
        at = dict(steps)
        assert at["top rgb"] - at["top heart"] >= 1.0 + 0.3 - 0.05

        steps.clear()
        _t.sleep(0.8)                                    # off for a while (the watcher sees it off)
        power.backend.screens_on = True                  # a key wakes the screens
        assert wait_for(lambda: [n for n, _ in steps] == ["top rgb", "strips on", "top heart"], 5), steps
        at = dict(steps)
        assert at["top heart"] - at["top rgb"] >= 1.0 + 0.3 - 0.05
        steps.clear()
        power.monitors_on()                              # pressed anyway: the top is not toggled off
        assert [n for n, _ in steps] == ["screens True"]

        power.monitors_off()
        power._dark = False                              # (no wake this time)
        steps.clear()
        power.monitors_on()                              # by the key: lights, the screens, the top's heart
        assert [n for n, _ in steps] == ["top rgb", "strips on", "screens True", "top heart"]
    finally:
        power._running = False
        house.stop()


def test_the_monitors_actions_switch_the_desks_screens(cm):
    power = cm.services.get("Power")
    a, b = cm.displays()[:2]
    assert cm.devices.screen_roles() == ["desk", "cinema"]
    power.monitors_off()
    power._dark = False
    assert power.backend.screens_switched is None       # no desk: every screen, the OS's standby
    for d in cm.displays():
        if d.id != a.id:
            cm.devices.set_screen_role(d.id, "desk")    # shared: every screen on the desk
    cm.devices.set_screen_role(a.id, "cinema")
    assert cm.store.section("devices")["screens"][a.id] == {"name": a.name, "role": "cinema"}
    power.monitors_on()
    assert a.connector not in power.backend.screens_switched and b.connector in power.backend.screens_switched
    cm.devices.set_screen_role(a.id, "desk")
    power.monitors_off()
    power._dark = False
    assert power.backend.screens_switched is None       # all of them on the desk: the standby again
    cm.devices.set_screen_number(a.id, 2)
    cm.devices.set_screen_number(a.id, None)             # its number gone, its role kept
    assert cm.store.section("devices")["screens"][a.id] == {"name": a.name, "role": "desk"}
    with pytest.raises(ValueError):
        cm.devices.set_screen_role(a.id, "kitchen")
    cm.devices.set_screen_roles(["cinema", "projector"])  # the desk gone: its screens lose it
    assert all(s["role"] is None for s in cm.devices.screens())
    power.monitors_off()
    power._dark = False
    assert power.backend.screens_switched is None


def test_no_desk_screen_connected_switches_only_the_lights(cm):
    power = cm.services.get("Power")
    devices = cm.store.section("devices", {}) or {}
    devices["screens"] = {"gone": {"name": "Old one", "role": "desk"}}
    cm.store.put_section("devices", devices)
    power.backend.screens_switched = "untouched"
    power.monitors_off()
    assert power.backend.screens_switched == "untouched" and power._lit is False


def test_powers_screens_off_setting_becomes_the_desk(cm):
    a, b = cm.displays()[:2]
    cm.devices.set_screen_number(b.id, 1)
    services = cm.store.section("services", {})
    services.setdefault("Power", {}).setdefault("settings", {})["Screens off"] = "1, 2"
    cm.store.put_section("services", services)
    roles = {s["id"]: s["role"] for s in cm.devices.screens()}
    assert roles[b.id] == "desk" and roles[a.id] is None   # not numbered 1 or 2: not on the desk
    assert "Screens off" not in cm.store.section("services")["Power"]["settings"]
    assert "Screens off" not in cm.services.settings("Power")


def test_the_monitors_flag_becomes_the_desk(cm):
    a, b = cm.displays()[:2]
    devices = cm.store.section("devices", {}) or {}
    devices["screens"] = {a.id: {"name": a.name, "monitors": False}, b.id: {"name": b.name, "number": 1}}
    cm.store.put_section("devices", devices)
    roles = {s["id"]: s["role"] for s in cm.devices.screens()}
    assert roles[a.id] is None and roles[b.id] == "desk"
    assert all(i == a.id or r == "desk" for i, r in roles.items() if i in {d.id for d in cm.displays()})
    assert not any("monitors" in v for v in cm.store.section("devices")["screens"].values())


def test_the_page_sets_a_screens_role(cm):
    from fastapi.testclient import TestClient
    from cyanmanager.api.server import create_app
    a = cm.displays()[0]
    c = TestClient(create_app(cm))
    r = c.put(f"/api/devices/screens/{a.id}", json={"role": "cinema"})
    assert r.status_code == 200
    assert next(s for s in r.json()["screens"] if s["id"] == a.id)["role"] == "cinema"
    assert c.put(f"/api/devices/screens/{a.id}", json={"role": "nope"}).status_code == 400
    r = c.put("/api/devices/screen-roles", json={"roles": ["desk", "Cinema", "tv"]})
    assert r.status_code == 200 and r.json()["screen_roles"] == ["desk", "cinema", "tv"]


def test_pc_devices_is_read_as_lights():
    from cyanmanager.core.store import _upgrade
    d = {"services": {"PC devices": {"enabled": True, "settings": {}}}}
    _upgrade(d)
    assert d["services"] == {"Lights": {"enabled": True, "settings": {}}}


def test_desk_keys_sounds_and_voices(cm):
    keys, sound = cm.platform.backends["Input"], cm.platform.backends["Sound"]
    cm.services.run_action("PLAY_PAUSE")
    cm.services.run_action("RING_ALARM")
    cm.services.run_action("SPECIAL")
    assert keys.done == [("press", "play/pause")]
    assert sound.played[0][0] == "wav" and sound.played[1] == "shocking.mp3"
    v = cm.platform.config_dir / "voices" / "Emi"
    v.mkdir(parents=True)
    for n in ("a.m4a", "b.m4a"):
        (v / n).write_bytes(b"")
    desk = cm.services.get("Desk")
    assert desk.voices() == ["Emi"]
    first, second = desk.play_voice("Emi"), desk.play_voice("Emi")
    assert first != second                       # not the same clip twice in a row
    with pytest.raises(KeyError):
        desk.play_voice("nobody")


def test_shutdown_window_and_nobody_there(cm, monkeypatch):
    from datetime import time as t
    assert in_window(t(3, 0), t(2, 0), t(8, 0)) and not in_window(t(9, 0), t(2, 0), t(8, 0))
    assert in_window(t(23, 30), t(23, 0), t(1, 0)) and in_window(t(0, 30), t(23, 0), t(1, 0))
    power = cm.services.get("Power")
    backend = cm.platform.backends["Power"]
    cm.services.set_settings("Power", {"When idle": "Restart", "Idle for (min)": 0,
                                       "Idle from": "00:00", "Idle to": "23:59"})
    power.COUNTDOWN = 3
    power._last_pos = backend.pos
    power._since = time.time() - 5
    cm.services.last_interaction = time.time() - 5
    import cyanmanager.services.power.prompt as prompt
    monkeypatch.setattr(prompt, "PromptProcess", lambda *a: type("P", (), {"close": lambda self: None})())
    power._prompt_done = 0.0
    power.tick()                                                # "still there?" first
    assert power._prompt is not None and backend.shutdown is None
    import cyanmanager.services.power.service as ps
    power._prompt_at -= ps.IDLE_PROMPT                          # nobody answered it
    power._since = cm.services.last_interaction = power._prompt_at - 1

    def move_soon():
        time.sleep(1.2)
        backend.pos = (5, 5)
    import threading
    threading.Thread(target=move_soon, daemon=True).start()
    old = ps.COUNTDOWN
    ps.COUNTDOWN = 3
    try:
        power.tick()               # nobody: the shutdown is announced, then the pointer moves
    finally:
        ps.COUNTDOWN = old
    assert backend.power_action == "restart"                    # what "When idle" says
    assert backend.shutdown is None and power.shutdown_at is None


def test_monitors_with_the_lights(cm):
    cm.services.run_action("SHUTDOWN_MONITORS")
    assert cm.platform.backends["Power"].screens_on is False
    cm.services.run_action("TURN_ON_MONITORS")
    assert cm.platform.backends["Power"].screens_on is True


def test_audio_stream_reaches_a_listener(cm):
    stream = cm.services.get("Audio Stream")
    stream.start()

    async def listen():
        listener = stream.listen(asyncio.get_running_loop())
        got = [await asyncio.wait_for(listener.queue.get(), 3) for _ in range(3)]
        stream.stop_listening(listener)
        return got
    try:
        got = asyncio.run(listen())
    finally:
        stream.stop()
    assert got[0]["type"] == "format" and got[0]["rate"] == 48000
    assert isinstance(got[1], bytes) and len(got[1]) == 3840


def _client(cm, controls=True):
    from cyanmanager.services.api_server.app import create_app as api_app
    from cyanmanager.services.api_server.auth import Users
    svc = cm.services.get("API Server")
    users = Users(lambda: "", lambda: ("", ""))
    users._users = {"me": {"token_sha256": hashlib.sha256(b"tok").hexdigest(), "controls": controls}}
    c = TestClient(api_app(svc, users))
    return c, {"Authorization": "Basic " + base64.b64encode(b"me:tok").decode()}


def test_api_server_routes(cm):
    c, auth = _client(cm)
    assert c.get("/info").status_code == 401
    info = c.get("/info", headers=auth).json()
    assert info["volume"] == 0.2 and info["device"] == "SPDIF-Out"
    assert "TOP_HEART" in c.get("/functions", headers=auth).json()
    r = c.post("/functions/SET_VOLUME/run", headers=auth, json={"slide_value": 0.5}).json()
    assert r["status"] == "ok" and r["info"]["volume"] == 0.5
    assert c.post("/functions/NOPE/run", headers=auth).status_code == 404
    with c.websocket_connect("/ws", headers=auth) as ws:
        ws.send_text('{"t": "move", "dx": 3, "dy": -2}')
        ws.send_text('{"t": "text", "insert": "hi", "delete": 1}')
        ws.send_text('{"t": "click"}')
    keys = cm.platform.backends["Input"]
    assert wait_for(lambda: len(keys.done) == 4)
    assert keys.done == [("move", 3, -2), ("press", "backspace"), ("type", "hi"), ("click", "left")]


def test_api_server_needs_the_controls_panel(cm):
    c, auth = _client(cm, controls=False)
    assert c.get("/info", headers=auth).status_code == 401
    assert c.get("/docling/status/x", headers=auth).status_code == 404     # any user may


def test_small_parsers():
    assert parse_color("#00b4ff") == (0, 180, 255) == parse_color("0,180,255")
    assert split_chord("ctrl+shift+t") == ["ctrl", "shift", "t"] and split_chord("+") == ["+"]


def test_a_service_lists_and_installs_its_missing_packages(cm, tmp_path, monkeypatch):
    from cyanmanager.core import deps
    req = tmp_path / "requirements.txt"
    req.write_text("# comment\n--extra-index-url https://x\nfastapi\nno-such-package-xyz\n"
                   'other-os-only; sys_platform == "nonexistent"\n')
    assert deps.missing(req) == ["no-such-package-xyz"]
    docling = cm.services.get("Docling")
    monkeypatch.setattr(type(docling), "requirements", property(lambda self: req))
    row = next(r for r in cm.services.describe() if r["name"] == "Docling")
    assert row["missing"] == ["no-such-package-xyz"] and not row["available"]
    assert row["why"] == "not installed: no-such-package-xyz"
    done = []
    object.__setattr__(cm.platform, "install_packages", lambda path, on_output=None: done.append(path) or (True, ""))
    c = TestClient(create_app(cm))
    assert c.post("/api/services/Docling/install").status_code == 200
    assert wait_for(lambda: done == [req] and not cm.services._installing)
    assert c.post("/api/services/nope/install").status_code == 404


def test_a_service_runs_its_own_install_script(cm, tmp_path):
    rgb = cm.services.get("Lights")
    (tmp_path / "lights.sh").write_text("echo hi\n")
    ran = []
    object.__setattr__(cm.platform, "install_script", lambda name: tmp_path / f"{name}.sh")
    object.__setattr__(cm.platform, "run_script", lambda path, env=None, on_output=None: ran.append(path) or (True, ""))
    import unittest.mock as m
    with m.patch.object(type(rgb), "available", property(lambda self: "OpenRGB is not installed")):
        row = next(r for r in cm.services.describe() if r["name"] == "Lights")
        assert row["installable"] and not row["available"]
        cm.services.install("Lights")
        assert wait_for(lambda: ran == [tmp_path / "lights.sh"] and not cm.services._installing)
    object.__setattr__(cm.platform, "install_script", None)
    assert not next(r for r in cm.services.describe() if r["name"] == "Lights")["installable"]


def test_a_failed_install_keeps_its_log(cm, tmp_path):
    from cyanmanager.core.deps import summary
    said = "Collecting x\n  error: subprocess-exited-with-error\nERROR: Failed to build 'x'\n[notice] new pip"
    assert summary(said) == "ERROR: Failed to build 'x'"
    rgb = cm.services.get("Lights")
    (tmp_path / "lights.sh").write_text("")
    object.__setattr__(cm.platform, "install_script", lambda name: tmp_path / f"{name}.sh")
    object.__setattr__(cm.platform, "run_script", lambda path, env=None, on_output=None: (False, said))
    import unittest.mock as m
    with m.patch.object(type(rgb), "available", property(lambda self: "no OpenRGB")):
        cm.services.install("Lights")
        assert wait_for(lambda: not cm.services._installing and cm.services.install_log("Lights"))
        row = next(r for r in cm.services.describe() if r["name"] == "Lights")
    assert row["error"] == "install failed: ERROR: Failed to build 'x'" and row["log"]
    c = TestClient(create_app(cm))
    assert "subprocess-exited-with-error" in c.get("/api/services/Lights/log").text


def test_a_service_is_starting_until_it_has_loaded(cm):
    import threading
    from cyanmanager.services.base import BaseService
    go = threading.Event()

    class Slow(BaseService):
        name, loads_in_background = "Slow", True

        def load(self):
            go.wait(3)
            if self.fail:
                raise RuntimeError("no GPU")

        def on_start(self):
            self.in_background(self.load)
    for fail, end in ((False, "running"), (True, "failed")):
        s = Slow(cm)
        s.fail = fail
        cm.services.register(s)
        status = lambda: next(r for r in cm.services.describe() if r["name"] == "Slow")   # noqa: E731
        assert status()["status"] == "stopped"
        s.start()
        assert status()["status"] == "starting"
        go.set()
        assert wait_for(lambda: status()["status"] == end)
        if fail:
            assert "no GPU" in status()["error"]
        s.stop()
        assert status()["status"] == "stopped"
        go.clear()


def test_timer_opens_and_rings_the_alarm(cm):
    """SHOW_ALARM opens the platform's timer; when it ends, the Desk's alarm rings."""
    from cyanmanager.services.timer import NAME as TIMER
    timer = cm.platform.backends[TIMER]
    cm.services.start_all()
    try:
        assert wait_for(lambda: cm.services.get("Timer").running)
        cm.services.run_action("SHOW_ALARM")
        assert timer.shown == 1
        sound = cm.platform.backends["Sound"]
        timer.ring()                                  # the time is up
        assert sound.played and sound.played[-1][0] == "wav"
    finally:
        cm.services.stop_all()
    assert timer.ring is None


def test_alarm_as_loud_at_any_volume():
    """At its full up to the turning volume; above it, lower by what the volume adds."""
    from cyanmanager.services.desk.service import relative_volume
    full = -26.0
    assert relative_volume(0.15, -40.0, full) == 1.0                    # below: at its full
    assert relative_volume(0.15, float("-inf"), full) == 1.0
    assert relative_volume(0.15, full, full) == 1.0                     # the turning point
    assert relative_volume(0.10, full, full) == pytest.approx(2 / 3)    # SPECIAL: as the old 0.1 / 0.15
    for db in (0, -3, -10, -20):                                         # above: out = played + system's dB
        assert 20 * math.log10(relative_volume(0.15, db, full)) + db == pytest.approx(full)


def test_turning_point_by_default_as_loud_as_the_old_one(cm):
    """In dB, the same on every OS: the old table's turning point (16.1% on Windows)."""
    from cyanmanager.platform.windows import curve
    from cyanmanager.services.desk.service import DEFAULT_FULL_DB, FULL_AT, OLD_FULL_DB
    assert DEFAULT_FULL_DB == -26.9 and curve.decibels_at(0.161) == pytest.approx(OLD_FULL_DB, abs=0.05)
    assert cm.services.get("Desk").setting(FULL_AT) == -26.9


def test_desk_setting_moves_the_turning_point(cm):
    desk, vol = cm.services.get("Desk"), cm.platform.backends["Volume"]
    cm.services.set_settings("Desk", {"Alarm full up to (dB)": -40})
    vol.set_level(0.20)                                   # PipeWire's 20%: -41.9 dB, below the turning point
    assert desk._relative(0.15) == 1.0
    vol.set_level(0.40)                                   # -23.9 dB: lower by what it is above -40
    assert 20 * math.log10(desk._relative(0.15)) == pytest.approx(-40 - 60 * math.log10(0.4))
    vol.set_level(0.20)
    cm.services.set_settings("Desk", {"Alarm full up to (dB)": 7})      # above 0: as at 0 dB, the top
    assert desk._relative(0.15) == 1.0


@pytest.mark.skipif(not shutil.which("pactl") or not shutil.which("pw-record"), reason="PipeWire only")
def test_pipewire_takes_off_what_it_says(tmp_path):
    """Measured on a silent output of its own (a null sink): what comes out of it at each volume is
    what pactl's dB says, and the curve the Linux volume backend uses (to 0.25 dB)."""
    from cyanmanager.services.desk.service import alarm_wav
    src = tmp_path / "src.wav"
    src.write_bytes(alarm_wav(seconds=0.5, volume=1.0))
    sink = f"cm_test_{os.getpid()}"
    mod = subprocess.run(["pactl", "load-module", "module-null-sink", f"sink_name={sink}"],
                         capture_output=True, text=True, check=True).stdout.strip()
    try:
        out = {}
        for level in (100, 50, 25):
            subprocess.run(["pactl", "set-sink-volume", sink, f"{level}%"], check=True)
            said = float(re.findall(r"(-?[\d.]+) dB", subprocess.run(
                ["pactl", "get-sink-volume", sink], capture_output=True, text=True).stdout)[0])
            rec = tmp_path / f"{level}.wav"
            p = subprocess.Popen(["pw-record", "--target", sink, "-P", "{ stream.capture.sink=true }",
                                  "--format", "s16", "--channels", "1", "--rate", "44100", str(rec)])
            time.sleep(0.4)
            subprocess.run(["pw-play", "--target", sink, str(src)], check=True)
            time.sleep(0.3)
            p.terminate()
            p.wait()
            out[level] = (said, _rms_db(rec))
        from cyanmanager.platform.linux_kde.volume import KdeVolume
        curve = KdeVolume.decibels_at.__get__(object())
        for level in (50, 25):                 # the drop from full volume: measured, said, our curve
            measured = out[level][1] - out[100][1]
            assert measured == pytest.approx(out[level][0] - out[100][0], abs=0.25)
            assert measured == pytest.approx(curve(level / 100), abs=0.25)
    finally:
        subprocess.run(["pactl", "unload-module", mod])


def _rms_db(path) -> float:
    import struct
    import wave
    with wave.open(str(path)) as w:
        data = w.readframes(w.getnframes())
    vals = struct.unpack(f"<{len(data) // 2}h", data)
    edge = max(abs(v) for v in vals) / 10            # from its first sound to its last: not the silence around
    loud = [i for i, v in enumerate(vals) if abs(v) > edge]
    part = vals[loud[0]:loud[-1] + 1]
    return 10 * math.log10(sum(v * v for v in part) / len(part) / 32768 ** 2)


def _room_log(cm, monkeypatch):
    """CyanHouse's commands as they go out, without a CyanHouse."""
    sent = []
    monkeypatch.setattr(cm.services.get("CyanHouse"), "send",
                        lambda topic, cmd, wait=False, timeout=2: sent.append(f"{topic} {cmd}"))
    return sent


def test_screens_off_twice_leaves_the_ceiling_light_off(cm, monkeypatch):
    """The ceiling light's "rgb" is a toggle: a second "off" switches only the screens."""
    sent = _room_log(cm, monkeypatch)
    power = cm.services.get("Power")
    power.monitors_off()
    assert sent.count("top rgb") == 1
    power.monitors_off()
    assert sent.count("top rgb") == 1
    power.monitors_on()
    assert sent.count("top rgb") == 2


def test_power_settings_change_without_running_the_start_again(cm, monkeypatch):
    """Its settings are read as it goes: a change does not restart it (the start's screens and
    lights on again), and the start runs once, not on each start of the service."""
    sent = _room_log(cm, monkeypatch)
    power = cm.services.get("Power")
    power.start()
    try:
        assert wait_for(lambda: "top heart" in sent)
        n = len(sent)
        cm.services.set_settings("Power", {"Mouse Jiggle": True})
        power.stop()
        power.start()
        time.sleep(0.5)
        assert len(sent) == n
    finally:
        power.stop()


def test_no_jiggle_at_the_lock_screen(cm):
    power = cm.services.get("Power")
    backend, mouse = power.backend, cm.platform.backends["Input"]
    cm.services.set_settings("Power", {"Mouse Jiggle": True, "Idle from": "00:00", "Idle to": "00:00"})
    power._last_pos = backend.pos
    cm.services.last_interaction = time.time() - 120
    moved = lambda: sum(1 for d in mouse.done if d[0] == "move")
    backend.locked = True
    power.tick()
    assert moved() == 0
    backend.locked = False
    power.tick()
    assert moved() == 2


def test_an_install_log_fills_while_it_runs(cm, tmp_path):
    """What the script says is in the log as it says it, not only once it has ended."""
    import threading
    import unittest.mock as m
    rgb = cm.services.get("Lights")
    (tmp_path / "lights.sh").write_text("")
    go_on = threading.Event()

    def script(path, env=None, on_output=None):
        on_output("downloading\n")
        go_on.wait(10)
        on_output("done\n")
        return True, "downloading\ndone"
    object.__setattr__(cm.platform, "install_script", lambda name: tmp_path / f"{name}.sh")
    object.__setattr__(cm.platform, "run_script", script)
    with m.patch.object(type(rgb), "available", property(lambda self: "no OpenRGB")):
        cm.services.install("Lights")
        assert wait_for(lambda: "downloading" in cm.services.install_log("Lights"))
        assert "Lights" in cm.services._installing and "done" not in cm.services.install_log("Lights")
        assert next(r for r in cm.services.describe() if r["name"] == "Lights")["log"]
        go_on.set()
        assert wait_for(lambda: not cm.services._installing)


def test_run_gives_each_line_as_it_comes():
    import sys
    from cyanmanager.platform.common.packages import _run
    got = []
    ok, out = _run([sys.executable, "-c", "print('one'); print('two'); raise SystemExit(3)"], got.append)
    assert not ok and got[:2] == ["one\n", "two\n"] and "exited with 3" in got[-1] and out.startswith("one\ntwo")


def test_a_cpu_torch_is_missing_where_cuda_is_asked(tmp_path, monkeypatch):
    """PyPI's torch for Windows is CPU only and may be newer than the CUDA index's: pip takes it.
    Where the file names PyTorch's CUDA index, a +cpu build counts as missing; elsewhere it is fine."""
    import importlib.metadata as md
    from cyanmanager.core import deps
    cuda = tmp_path / "cuda.txt"
    cuda.write_text("numpy\n--extra-index-url https://download.pytorch.org/whl/cu130\ntorch\ntorchvision\n")
    plain = tmp_path / "plain.txt"
    plain.write_text("torch\n")
    versions = {"numpy": "2.0", "torch": "2.15.0+cpu", "torchvision": "0.30.0+cu130"}
    def version(name):
        if name not in versions:
            raise md.PackageNotFoundError(name)
        return versions[name]
    monkeypatch.setattr(md, "distribution", lambda name: version(name))
    monkeypatch.setattr(deps, "build_version", lambda name: versions.get(name))
    assert deps.cuda_index(cuda) == "https://download.pytorch.org/whl/cu130" and deps.cuda_index(plain) is None
    assert deps.torch_packages(cuda) == ["torch", "torchvision"] and deps.torch_packages(plain) == []
    assert deps.missing(cuda) == ["torch (CPU build)"]
    assert deps.missing(plain) == []                     # no CUDA asked for: a CPU torch will do
    versions["torch"] = "2.14.1+cu130"
    assert deps.missing(cuda) == []


def test_torch_installed_from_the_cuda_index_first(tmp_path, monkeypatch):
    """The CPU build goes, then torch comes from the CUDA index alone, then the rest of the file."""
    from cyanmanager.platform.common import packages
    req = tmp_path / "requirements.txt"
    req.write_text("numpy\n--extra-index-url https://download.pytorch.org/whl/cu130\ntorch\n")
    ran = []
    monkeypatch.setattr(packages, "_run", lambda cmd, on_output=None, **kw: ran.append(cmd[3:]) or (True, ""))
    monkeypatch.setattr(packages, "cpu_builds", lambda path: ["torch"])
    monkeypatch.setattr(packages, "missing", lambda path: [])
    ok, _ = packages.install(req)
    assert ok and ran[0][:3] == ["uninstall", "-y", "torch"]
    assert ran[1][0] == "install" and ran[1][-3:] == ["--index-url", "https://download.pytorch.org/whl/cu130", "torch"]
    assert ran[2][0] == "install" and ran[2][-2:] == ["-r", str(req)]


def test_a_service_does_not_start_while_it_installs(cm, tmp_path):
    import threading
    import unittest.mock as m
    rgb = cm.services.get("Lights")
    (tmp_path / "lights.sh").write_text("")
    go_on = threading.Event()
    object.__setattr__(cm.platform, "install_script", lambda name: tmp_path / f"{name}.sh")
    object.__setattr__(cm.platform, "run_script", lambda path, env=None, on_output=None: go_on.wait(10) or (True, ""))
    with m.patch.object(type(rgb), "available", property(lambda self: "no OpenRGB")):
        cm.services.install("Lights")
    assert cm.services.why_not(rgb) == "installing"      # its packages may look there before they are
    go_on.set()
    assert wait_for(lambda: not cm.services._installing)


def test_install_output_never_breaks_on_its_bytes():
    """A byte the encoding lacks (0x81: ü in a German console's cp850, nothing in cp1252) is shown
    as a replacement character, never the install's failure."""
    import sys
    from cyanmanager.platform.common.packages import _run
    ok, out = _run([sys.executable, "-c", r"import sys; sys.stdout.buffer.write(b'Zeichen \x81\n')"])
    assert ok and out.startswith("Zeichen ")


@pytest.mark.skipif(sys.platform != "win32", reason="Windows PowerShell")
def test_a_powershell_script_is_read_in_its_code_page(tmp_path):
    from cyanmanager.platform.common.packages import run_script
    script = tmp_path / "t.ps1"
    script.write_text("Write-Output ('Gr' + [char]0xFC + [char]0xDF + 'e')\nexit 2\n", encoding="ascii")
    ok, out = run_script(script)
    assert not ok and out.splitlines()[0] == "Grüße" and "exited with 2" in out


def test_build_version_read_from_the_package_itself(tmp_path, monkeypatch):
    """PyPI's metadata says 2.15.0; the package's version.py says 2.15.0+cpu."""
    import importlib.metadata as md
    from cyanmanager.core import deps
    (tmp_path / "torch").mkdir()
    (tmp_path / "torch" / "version.py").write_text("from typing import Optional\n__version__ = '2.15.0+cpu'\ncuda: Optional[str] = None\n")
    class Dist:
        version = "2.15.0"
        def locate_file(self, p): return tmp_path / p
    monkeypatch.setattr(md, "distribution", lambda name: Dist())
    assert deps.build_version("torch") == "2.15.0+cpu"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows PowerShell")
def test_a_powershell_script_gets_its_own_modules(tmp_path, monkeypatch):
    """PowerShell 7's module folders in the environment would give Windows PowerShell 7's Archive module."""
    from cyanmanager.platform.common.packages import run_script
    monkeypatch.setenv("PSModulePath", r"C:\Program Files\PowerShell\7\Modules")
    script = tmp_path / "m.ps1"
    script.write_text("(Get-Module -ListAvailable Microsoft.PowerShell.Archive | Select-Object -First 1).Path\n", encoding="ascii")
    ok, out = run_script(script)
    assert ok and "WindowsPowerShell" in out and "PowerShell\7" not in out


def test_a_light_waits_for_openrgb_to_find_its_devices(cm, monkeypatch):
    """At the session's start OpenRGB answers before it has found the devices: the colour is
    asked again until it has, but only then -- later, a device that is not there fails at once."""
    import cyanmanager.services.lights.service as rgb
    s = cm.services.get("Lights")
    answers = [ConnectionRefusedError(), False, False, True]   # not listening, no device yet x2, set
    asked = []

    def fake_set(kind, color):
        asked.append(kind)
        a = answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a
    monkeypatch.setattr(s, "_set", fake_set)
    monkeypatch.setattr(s, "sleep", lambda _s: False)
    s._started = time.monotonic()
    s.set_color("mousepad", rgb.ON)
    assert len(asked) == 4 and not answers

    s._started = time.monotonic() - rgb.DETECTING - 1                   # long after the start
    monkeypatch.setattr(s, "_set", lambda kind, color: False)
    with pytest.raises(ValueError, match="sees no mousepad"):
        s.set_color("mousepad", rgb.ON)


def test_uvicorn_can_serve_websockets():
    """The mouse pad (/ws) and the PC audio (/ws/audio) are WebSockets: uvicorn takes them only
    with a WebSocket library installed, else it answers them as plain GETs (404). The test
    client does not go through uvicorn, so the other tests would not see it missing."""
    import importlib.util
    assert importlib.util.find_spec("websockets") or importlib.util.find_spec("wsproto")


@pytest.mark.skipif(sys.platform != "linux", reason="KDE Plasma")
def test_kde_reloads_plasmas_audio_module_when_it_turns_its_symbol_off_and_on(tmp_path, monkeypatch):
    """kded's audioshortcutsservice shows Plasma's symbol on every volume change and reads
    VolumeOsd/MuteOsd only as it loads: written, it is loaded again (else both symbols show)."""
    import types
    from cyanmanager.platform.linux_kde import volume
    from cyanmanager.platform.linux_kde.borrowed import Borrowed
    calls = []

    def run(cmd, **kw):
        calls.append(cmd)
        return types.SimpleNamespace(returncode=0, stdout="true\n", stderr="")
    monkeypatch.setattr(volume.subprocess, "run", run)
    monkeypatch.setattr(volume.subprocess, "Popen", lambda *a, **k: types.SimpleNamespace(stdout=iter(()), terminate=lambda: None))
    v = object.__new__(volume.KdeVolume)
    v.borrowed, v.osd, v._watch, v._last = Borrowed(tmp_path / "b.json"), types.SimpleNamespace(start=lambda: None, stop=lambda: None), None, None
    v._read = lambda: None
    reloads = lambda: [c[-2].rsplit(".", 1)[1] for c in calls if c[0] == "gdbus"]   # noqa: E731
    v.start_display()
    n = len(volume.PLASMA_OSD)          # the volume's, the mute's and the output's symbols
    assert [c[-1] for c in calls if c[0] == "kwriteconfig6"] == ["false"] * n
    assert reloads() == ["unloadModule", "loadModule"]
    v.stop_display()
    assert [c[-1] for c in calls if c[0] == "kwriteconfig6"][-n:] == ["true"] * n
    assert reloads() == ["unloadModule", "loadModule"] * 2
    calls.clear()
    v.give_back()                       # nothing borrowed: Plasma left alone
    assert calls == []


def test_audio_roles_are_the_profiles(cm):
    c = TestClient(create_app(cm))
    assert c.get("/api/devices").json()["roles"] == ["speakers", "headphones"]
    c.put("/api/devices/audio/bt", json={"role": "headphones"})
    dev = c.put("/api/devices/roles", json={"roles": ["speakers", "Living Room"]}).json()
    assert dev["roles"] == ["speakers", "living room"]
    assert {o["id"]: o["role"] for o in dev["audio"]}["bt"] is None          # headphones are gone
    names = set(cm.services.actions())
    assert "LIVING_ROOM" in names and "HEADPHONES" not in names
    c.put("/api/devices/audio/bt", json={"role": "living room"})
    cm.services.run_action("LIVING_ROOM")
    assert cm.devices.output_role() == "living room"
    assert c.put("/api/devices/roles", json={"roles": ["a!"]}).status_code == 400
    assert c.put("/api/devices/roles", json={"roles": ["tv-1", "tv 1"]}).status_code == 400   # one action
    assert cm.store.section("devices")["roles"] == ["speakers", "living room"]


def test_every_service_has_its_thumbnail():
    """The square left of each card on the services page: services/<its folder>/thumbnail.png."""
    from pathlib import Path
    import cyanmanager.services as services
    root = Path(services.__file__).parent
    folders = [d for d in root.iterdir() if (d / "service.py").is_file()]
    assert folders
    for d in folders:
        png = d / "thumbnail.png"
        assert png.is_file() and png.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n", d.name


def test_an_old_profile_reads_start_and_shutdown_as_power():
    from cyanmanager.core.store import _upgrade
    d = {"services": {"Start&Shutdown": {"enabled": False, "settings": {
        "Shutdown": True, "Inactivity to Shutdown": 30, "Shutdown from": "01:00", "Shutdown to": "06:00",
        "Screens off": "1"}}}}
    _upgrade(d)
    assert d["services"] == {"Power": {"enabled": False, "settings": {
        "When idle": "Shutdown", "Idle for (min)": 30, "Idle from": "01:00", "Idle to": "06:00", "Screens off": "1"}}}
    d = {"services": {"Start&Shutdown": {"settings": {"Shutdown": False}}}}
    _upgrade(d)
    assert d["services"]["Power"]["settings"] == {"When idle": "Nothing"}


def test_idle_lowers_the_volume_level_by_level(cm, monkeypatch):
    import cyanmanager.services.power.service as ps
    import cyanmanager.services.power.prompt as prompt
    monkeypatch.setattr(prompt, "PromptProcess", lambda *a: type("P", (), {"close": lambda self: None})())
    power, vol = cm.services.get("Power"), cm.services.get("Volume")
    cm.services.set_settings("Power", {"When idle": "Lower volume", "Idle for (min)": 1,
                                       "Idle from": "00:00", "Idle to": "23:59"})
    power._last_pos = cm.platform.backends["Power"].pos

    def nobody_for_long():
        power._since = cm.services.last_interaction = time.time() - 120
        power._prompt_done = 0.0
        power.tick()                                                # "still there?" first
        assert power._prompt is not None and power._fade_next is None
        power._prompt_at -= ps.IDLE_PROMPT                          # nobody answered it
        power._since = cm.services.last_interaction = power._prompt_at - 1

    vol.go(3)
    power.tick()
    assert power._volume_event in vol.listeners
    nobody_for_long()
    power.tick()
    assert vol.current() == 2 and power._fade_next is not None      # one level down at once
    vol._changed_elsewhere(vol.backend.level(), False)              # the event of our own step
    power.tick()
    assert vol.current() == 2 and power._fade_next is not None      # not someone there
    power._fade_next = time.time() - 1                              # FADE_EVERY later
    power.tick()
    assert vol.current() == 1 and power._fade_next is not None

    power._own_until = 0                                            # a while after our own step
    vol.backend.set_level(0.9)                                      # changed by someone: as the mouse
    vol._changed_elsewhere(0.9, False)                              # (the OS's event)
    power.tick()
    assert power._fade_next is None and time.time() - power._since < 2
    assert time.time() - cm.services.last_interaction < 2
    power.tick()
    assert vol.backend.level() == 0.9                               # the idle wait starts over

    vol.go(1)
    power.tick()
    nobody_for_long()
    power.tick()
    assert vol.current() == 0 and power._fade_next is None          # down to 0: done
    power._own_until = 0
    vol.go(3)                                                       # up again by someone, at 0
    vol._changed_elsewhere(vol.backend.level(), False)
    power.tick()
    assert time.time() - power._since < 2                           # a new idle wait
    nobody_for_long()
    power.tick()
    assert vol.current() == 2                                       # and it lowers it again
    assert "Lower volume" in ps.IDLE_ACTIONS


def test_media_player_names_read_well():
    from cyanmanager.platform.linux_kde.media import _pretty
    assert _pretty("Mozilla org.mozilla.firefox") == "Mozilla Firefox"
    assert _pretty("Spotify") == "Spotify"


def test_the_page_switches_a_monitors_input(cm):
    from fastapi.testclient import TestClient
    from cyanmanager.api.server import create_app
    a = cm.displays()[0]
    c = TestClient(create_app(cm))
    got = c.get("/api/devices/inputs").json()
    assert got[a.id]["current"] == 3 and {x["name"] for x in got[a.id]["choices"]} == {"VGA-1", "DVI-1"}
    assert c.put(f"/api/devices/screens/{a.id}", json={"input": 1}).status_code == 200
    assert c.get("/api/devices/inputs").json()[a.id]["current"] == 1
    assert c.put(f"/api/devices/screens/{a.id}", json={"input": "x"}).status_code == 400
    assert c.put("/api/devices/screens/nobody", json={"input": 1}).status_code == 404


def test_ddc_inputs_from_capabilities():
    from cyanmanager.platform.common import ddc_inputs
    caps = "(prot(monitor)vcp(04 10 14(04 05 08) 60(01 03 0F) D6(01 04))mccs_ver(2.2))"
    assert ddc_inputs.from_capabilities(caps) == [1, 3, 15]
    assert ddc_inputs.from_capabilities("(vcp(04 0C 14(04 05 08) 62 FF))") == []
    assert [c["name"] for c in ddc_inputs.choices([], 3)][:2] == ["VGA-1", "DVI-1"]
    assert ddc_inputs.choices([1, 3], 0x42)[-1]["name"] == "Input 0x42"


def test_identical_monitors_are_paired_in_order(monkeypatch):
    from cyanmanager.platform.linux_kde import ddc
    found = [{"bus": 21, "connector": "DP-2", "model": "24N1A", "monitor": "HKC:24N1A:1"},
             {"bus": 19, "connector": "DP-2", "model": "24N1A", "monitor": "HKC:24N1A:1"}]
    monkeypatch.setattr(ddc, "displays", lambda refresh=False: found)
    screens = [{"connector": "DP-4", "name": "HKC 24N1A"}, {"connector": "DP-2", "name": "HKC 24N1A"},
               {"connector": "HDMI-A-3", "name": "HISENSE"}]
    assert ddc.screen_buses(screens) == {"DP-2": 19, "DP-4": 21}


def test_monitor_profiles_save_and_apply_the_screens(cm):
    from fastapi.testclient import TestClient
    from cyanmanager.api.server import create_app
    a, b = cm.displays()[:2]
    power = cm.platform.backends["Power"]
    c = TestClient(create_app(cm))
    cm.set_primary([b.id])
    c.put(f"/api/devices/screens/{a.id}", json={"input": 1})
    r = c.put("/api/devices/monitor-profiles/Gaming")
    assert r.status_code == 200
    p = r.json()["monitor_profiles"][0]
    assert p["name"] == "Gaming" and p["action"] == "MONITORS_GAMING" and p["primary"] == b.id
    assert p["screens"][a.id]["input"] == 1
    cm.set_primary([a.id])
    c.put(f"/api/devices/screens/{a.id}", json={"input": 3})
    assert "MONITORS_GAMING" in cm.services.actions()
    cm.services.run_action("MONITORS_GAMING")
    assert next(d for d in cm.displays() if d.primary).id == b.id
    assert power.input_of[a.connector] == 1
    assert c.put("/api/devices/monitor-profiles/gaming").json()["monitor_profiles"][0]["name"] == "gaming"
    assert c.put("/api/devices/monitor-profiles/!!").status_code == 400
    assert c.delete("/api/devices/monitor-profiles/GAMING").json()["monitor_profiles"] == []
    assert c.post("/api/devices/monitor-profiles/Gaming/apply").status_code == 404
