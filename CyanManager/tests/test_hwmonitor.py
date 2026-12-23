"""The hardware monitor: its readings kept, its page's API on its own port, hardware that comes
and goes; the sensors read here (psutil) and PresentMon's frames counted."""
from pathlib import Path
import json
import socket
import time
import urllib.request

import pytest

from cyanmanager.platform.common.sensors import Combined, PsutilSensors
from cyanmanager.services.hwmonitor import NAME


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _get(url):
    with urllib.request.urlopen(url, timeout=5) as r:
        return json.load(r)


def _wait(cond, timeout=5.0):
    end = time.monotonic() + timeout
    while not cond():
        assert time.monotonic() < end, "not in time"
        time.sleep(0.05)


def test_readings_kept_and_served_on_its_own_port(cm):
    port = _free_port()
    cm.services.set_settings(NAME, {"Port": port, "Interval": 0.2})
    svc = cm.services.get(NAME)
    fake = cm.platform.backends[NAME]
    svc.start()
    try:
        assert svc.page == f"http://127.0.0.1:{port}/"
        base = svc.page
        _wait(lambda: len(svc.samples) >= 2)
        now = _get(base + "api/sensors")
        assert {s["id"] for s in now["sensors"]} == {"cpu:load", "cpu:temp"}
        assert now["notes"] == ["GPU: not plugged in"] and now["read_ms"] >= 0

        fake.plugged = True                               # new hardware: in the list
        _wait(lambda: "gpu:load" in {s["id"] for s in svc.current()["sensors"]})
        assert _get(base + "api/sensors")["notes"] == []
        fake.plugged = False                              # gone: out of the list, its past kept
        _wait(lambda: "gpu:load" not in {s["id"] for s in svc.current()["sensors"]})

        h = _get(base + "api/history")
        assert len(h["t"]) == len(h["values"]["cpu:load"]) == len(h["values"]["gpu:load"])
        assert None in h["values"]["gpu:load"] and any(v == 5 for v in h["values"]["gpu:load"])
        later = _get(base + f"api/history?since={h['t'][-2]}")
        assert later["t"][0] == h["t"][-1]

        with urllib.request.urlopen(base, timeout=5) as r:
            assert b"Monitoring" in r.read()
        graphs = {"window": 60, "graphs": [{"title": "CPU", "sensors": [{"id": "cpu:load", "color": "#22d3ee"}]}]}
        req = urllib.request.Request(base + "api/graphs", data=json.dumps(graphs).encode(), method="PUT",
                                     headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=5).close()
        assert _get(base + "api/graphs") == graphs == cm.store.section("hwmonitor")
    finally:
        svc.stop()
    assert svc.page is None
    assert {d["name"]: d["page"] for d in cm.services.describe()}[NAME] is None


def test_history_is_bounded(cm):
    cm.services.set_settings(NAME, {"Port": _free_port(), "Interval": 0.2, "History": 1})
    svc = cm.services.get(NAME)
    svc.start()
    try:
        assert svc.samples.maxlen == 300            # a minute of readings, 5 a second
    finally:
        svc.stop()


def test_psutil_sensors_here():
    s = PsutilSensors()
    s.read()
    readings, notes = s.read()
    ids = {r["id"] for r in readings}
    assert {"cpu:load", "mem:load", "mem:used", "net:down", "net:up"} <= ids and notes == []
    assert all(set(r) == {"id", "group", "name", "unit", "value"} for r in readings)


def test_a_source_that_fails_says_so_and_the_others_are_read():
    class Broken:
        title = "Broken"

        def read(self):
            raise OSError("no such device")

    class Fine:
        def read(self):
            return [{"id": "x", "group": "Board", "name": "X", "unit": "", "value": 1.0}], []
    readings, notes = Combined(Broken(), Fine()).read()
    assert [r["id"] for r in readings] == ["x"] and notes == ["Broken: no such device"]


PM_HEADER = ("Application,ProcessID,SwapChainAddress,PresentRuntime,SyncInterval,PresentFlags,AllowsTearing,"
             "PresentMode,TimeInMs,MsBetweenSimulationStart,MsBetweenPresents,MsBetweenDisplayChange").split(",")


def _pm_row(app, pid, mode, t, between):
    return [app, str(pid), "0x1", "DXGI", "0", "512", "1", mode, f"{t:.4f}", "NA", between, "NA"]


def test_presentmon_fps_of_the_fullscreen_game_else_the_window_in_front():
    from cyanmanager.platform.windows.sensors import Presents
    p = Presents()
    p.header(PM_HEADER)
    p.add(_pm_row("cs2.exe", 10, "Hardware: Independent Flip", 0.0, "NA"), now=0)     # its first frame: no time since
    for i in range(1, 501):                 # 2.5 s at 200 fps: only the last second counted
        p.add(_pm_row("cs2.exe", 10, "Hardware: Independent Flip", i * 5.0, "5.0"), now=0)
    for i in range(1, 61):
        p.add(_pm_row("firefox.exe", 20, "Composed: Flip", i * 16.0, "16.0"), now=0)
    fps, frametime = p.readings(foreground=20, now=1)
    assert fps["id"] == "fps" and abs(fps["value"] - 200) < 1e-9 and frametime["value"] == 5.0
    assert len(p._apps[10]["frames"]) == 200

    p.add(_pm_row("firefox.exe", 20, "Composed: Flip", 2000.0, "16.0"), now=2.5)
    fps, _ = p.readings(foreground=20, now=3)       # the game stopped presenting 3 s ago: the window in front
    assert abs(fps["value"] - 62.5) < 1e-9 and 10 not in p._apps
    assert p.readings(foreground=99, now=3) == []    # in front: a window that presents nothing
    assert p.readings(foreground=20, now=10) == []


def test_presentmon_output_without_the_needed_columns_is_refused():
    from cyanmanager.platform.windows.sensors import Presents
    with pytest.raises(ValueError, match="MsBetweenPresents"):
        Presents().header(["Application", "ProcessID", "PresentMode", "TimeInMs"])


def test_intel_gpu_clock_and_usage_from_the_programs_counters(tmp_path, monkeypatch):
    """Two programs share one client (counted once), one has the video engine's two units."""
    import os
    import pytest
    pytest.importorskip("dbus_next")         # the KDE backend loads only on Linux
    from cyanmanager.platform.linux_kde import sensors as intel
    sys_, proc = tmp_path / "sys", tmp_path / "proc"
    pci = sys_ / "devices" / "0000:00:02.0"
    (sys_ / "bus" / "i915").mkdir(parents=True)
    pci.mkdir(parents=True)
    os.symlink(sys_ / "bus" / "i915", pci / "driver")
    card = sys_ / "class" / "drm" / "card1"
    card.mkdir(parents=True)
    os.symlink(pci, card / "device")
    (sys_ / "class" / "drm" / "card1-HDMI-A-1").mkdir()          # a connector: not a card
    (card / "gt_act_freq_mhz").write_text("1100\n")

    def program(pid, client, render, video):
        (proc / pid / "fd").mkdir(parents=True, exist_ok=True)
        (proc / pid / "fdinfo").mkdir(exist_ok=True)
        if not (proc / pid / "fd" / "5").is_symlink():
            os.symlink("/dev/dri/renderD128", proc / pid / "fd" / "5")
        (proc / pid / "fdinfo" / "5").write_text(
            f"drm-driver:\ti915\ndrm-client-id:\t{client}\ndrm-pdev:\t0000:00:02.0\n"
            f"drm-engine-render:\t{render} ns\ndrm-engine-video:\t{video} ns\ndrm-engine-capacity-video:\t2\n")
    program("100", 7, 0, 0)
    program("101", 7, 0, 0)                  # the same client, in a fork
    now = [1000.0]
    monkeypatch.setattr(intel.time, "monotonic", lambda: now[0])
    s = intel.IntelGpuSensors(str(sys_), str(proc))
    assert s.gpus == [("card1", "0000:00:02.0", "i915")]
    first, _ = s.read()
    assert [r["name"] for r in first] == ["Intel GPU clock"]       # usage: from the second reading
    now[0] += 1                                                    # a second later:
    program("100", 7, 400_000_000, 1_800_000_000)                  # 40 % render, 90 % of each video unit
    program("101", 7, 400_000_000, 1_800_000_000)
    readings, notes = s.read()
    got = {r["name"]: r["value"] for r in readings}
    assert got == {"Intel GPU clock": 1100.0, "Intel GPU usage": 90.0} and notes == []


# ------------------------------------------------------------------ the plugin

from cyanmanager.services.hwmonitor.plugin import check   # noqa: E402

GOOD = {"NAS": [{"id": "cpu:load", "group": "CPU", "name": "CPU usage", "unit": "%", "value": 12.5}]}


def test_a_good_answer_passes_as_dict_or_json():
    assert check(GOOD) == GOOD
    assert check(json.dumps(GOOD)) == GOOD


def test_a_bad_answer_is_turned_down_saying_why():
    import pytest
    s = GOOD["NAS"][0]
    for bad, why in [
        ("{nope", "not JSON"),
        ([], "not an object of machines"),
        ({"": [s]}, "machine's name"),
        ({"NAS": {}}, "not a list of sensors"),
        ({"NAS": [{**s, "extra": 1}]}, "unknown extra"),
        ({"NAS": [{k: v for k, v in s.items() if k != "unit"}]}, "missing unit"),
        ({"NAS": [{**s, "group": "Fridge"}]}, "is not one of"),
        ({"NAS": [{**s, "value": True}]}, "not a number"),
        ({"NAS": [{**s, "value": float("nan")}]}, "not a number"),
        ({"NAS": [{**s, "value": "12"}]}, "not a number"),
        ({"NAS": [s, s]}, "there twice"),
        ({"NAS": [{**s, "id": ""}]}, "id is not a text"),
    ]:
        with pytest.raises(ValueError, match=why):
            check(bad)


def _plugin(cm, tmp_path, code):
    (tmp_path / "plug.py").write_text(code)
    cm.services.set_settings(NAME, {"Port": _free_port(), "Interval": 0.2, "Plugins": str(tmp_path / "plug.py")})
    svc = cm.services.get(NAME)
    svc.start()
    return svc


def test_the_plugins_machines_join_this_pcs_sensors(cm, tmp_path):
    svc = _plugin(cm, tmp_path, "def fetch():\n    return " + repr(GOOD) + "\n")
    try:
        _wait(lambda: any(s["id"] == "@NAS:cpu:load" for s in svc.current()["sensors"]))
        nas = next(s for s in svc.current()["sensors"] if s["id"] == "@NAS:cpu:load")
        assert nas == {"id": "@NAS:cpu:load", "group": "CPU", "name": "CPU usage", "unit": "%",
                       "machine": "NAS", "value": 12.5}
        assert {"cpu:load", "cpu:temp"} <= {s["id"] for s in svc.current()["sensors"]}   # this PC's still there
    finally:
        svc.stop()


def test_a_turned_down_answer_shows_nothing_and_is_logged_not_shown(cm, tmp_path, caplog):
    caplog.set_level("INFO", logger="cyanmanager.services.hwmonitor.plugin")
    svc = _plugin(cm, tmp_path, "def fetch():\n    return {'NAS': [{'id': 'x'}]}\n")
    try:
        _wait(lambda: "missing group, name, unit, value" in svc.plugins[0].error)
        _wait(lambda: svc.plugins[0].module.fetch and len(svc.samples) >= 5)
        assert not any(s.get("machine") for s in svc.current()["sensors"])
        assert svc.current()["notes"] == ["GPU: not plugged in"]           # the fake PC's own, no plugin's
        said = [r.getMessage() for r in caplog.records if "turned down" in r.getMessage()]
        assert len(said) == 1 and "plug: its answer was turned down: NAS, sensor 1" in said[0]   # once, not every reading
    finally:
        svc.stop()


def test_a_plugin_that_raises_is_logged_once_and_again_when_it_answers(cm, tmp_path, caplog):
    caplog.set_level("INFO", logger="cyanmanager.services.hwmonitor.plugin")
    code = ("n = 0\ndef fetch():\n    global n\n    n += 1\n    if n < 4:\n"
            "        raise OSError(f'ssh: no route to host ({n})')\n    return " + repr(GOOD) + "\n")
    svc = _plugin(cm, tmp_path, code)
    try:
        _wait(lambda: any(s.get("machine") == "NAS" for s in svc.current()["sensors"]))
        msgs = [r.getMessage() for r in caplog.records if "plug" in r.getMessage()]
        assert msgs == ["hardware monitor plugin plug: fetch() failed: OSError: ssh: no route to host (1)",
                        "hardware monitor plugin plug: answers again"]
    finally:
        svc.stop()


def test_a_plugin_without_fetch_does_not_load(cm, tmp_path):
    svc = _plugin(cm, tmp_path, "x = 1\n")
    try:
        assert svc.plugins == [] and "did not load: it has no fetch() function" in svc.plugin_errors[0]
        assert svc.current()["notes"] in ([], ["GPU: not plugged in"])
    finally:
        svc.stop()


def test_a_slow_plugin_holds_up_nothing_and_is_not_asked_again_meanwhile(cm, tmp_path):
    svc = _plugin(cm, tmp_path, "import time\ncalls = []\ndef fetch():\n    calls.append(1)\n    time.sleep(1)\n"
                                "    return " + repr(GOOD) + "\n")
    try:
        _wait(lambda: len(svc.samples) >= 4)           # this PC's readings go on, every 0.2 s
        assert len(svc.plugins[0].module.calls) == 1        # the plugin still in its first fetch()
        _wait(lambda: any(s.get("machine") == "NAS" for s in svc.current()["sensors"]))
    finally:
        svc.stop()


def test_several_plugins_each_its_machines_one_machine_one_plugin(cm, tmp_path, caplog):
    """Each plugin as if alone (one that does not load leaves the others); a machine two give
    is the first's, the other's readings of it left out and said once."""
    caplog.set_level("INFO", logger="cyanmanager.services.hwmonitor.service")
    sensor = {"id": "cpu:load", "group": "CPU", "name": "CPU usage", "unit": "%", "value": 1}
    tmp_path = Path(cm.platform.config_dir)          # relative paths: from the config folder
    (tmp_path / "nas.py").write_text("def fetch():\n    return " + repr({"NAS": [sensor]}) + "\n")
    (tmp_path / "router.py").write_text("def fetch():\n    return " + repr({"Router": [{**sensor, "value": 2}],
                                                                              "NAS": [{**sensor, "value": 99}]}) + "\n")
    (tmp_path / "broken.py").write_text("x = 1\n")
    cm.services.set_settings(NAME, {"Port": _free_port(), "Interval": 0.2,
                                    "Plugins": " nas.py ; broken.py;router.py; "})
    svc = cm.services.get(NAME)
    svc.start()
    try:
        assert [p.name for p in svc.plugins] == ["nas", "router"]
        assert len(svc.plugin_errors) == 1 and "broken.py: did not load" in svc.plugin_errors[0]
        _wait(lambda: {"@NAS:cpu:load", "@Router:cpu:load"} <= {s["id"] for s in svc.current()["sensors"]})
        _wait(lambda: len(svc.samples) >= 5)
        values = {s["id"]: s["value"] for s in svc.current()["sensors"]}
        assert values["@NAS:cpu:load"] == 1 and values["@Router:cpu:load"] == 2      # NAS: nas.py's
        said = [r.getMessage() for r in caplog.records if "already plugin" in r.getMessage()]
        assert len(said) == 1 and "router.py: NAS is already plugin" in said[0]
    finally:
        svc.stop()
    assert svc.plugins == []


def test_mangohud_fps_from_the_last_games_log(tmp_path):
    import os
    import pytest
    pytest.importorskip("dbus_next")         # the KDE backend loads only on Linux
    from cyanmanager.platform.linux_kde.sensors import MangoHudFps
    logs, conf = tmp_path / "logs", tmp_path / "MangoHud" / "MangoHud.conf"
    m = MangoHudFps(logs, conf)
    assert m.read() == ([], [])                               # no game yet: nothing, and its config written
    assert f"output_folder={logs}" in conf.read_text() and "alpha=0" in conf.read_text()

    head = "os,cpu\nFedora,i5\nfps,frametime,cpu_load\n"
    old = logs / "old_2026-12-01_10-00-00.csv"
    old.write_text(head + "30.0,33.3,5\n")
    os.utime(old, (1, 1))
    (logs / "old_2026-12-01_10-00-00_summary.csv").write_text("x")
    game = logs / "game_2026-12-05_16-00-00.csv"
    game.write_text(head + "144.2,6.93,10\n" + "120.5,8.30,11\n" + "99")     # the last row half written
    readings, notes = m.read()
    assert {r["id"]: r["value"] for r in readings} == {"fps": 120.5, "frametime": 8.3} and notes == []
    assert sorted(p.name for p in logs.iterdir()) == [game.name]      # only the last game's log kept
    assert m.read()[0][0]["value"] == 120.5                   # the game over: its last values still said


def test_a_mangohud_config_of_the_users_is_left_alone(tmp_path):
    import pytest
    pytest.importorskip("dbus_next")
    from cyanmanager.platform.linux_kde.sensors import MangoHudFps
    conf = tmp_path / "MangoHud.conf"
    conf.write_text("fps_only\n")
    readings, notes = MangoHudFps(tmp_path / "logs", conf).read()
    assert readings == [] and "not CyanManager's" in notes[0] and conf.read_text() == "fps_only\n"


def test_fps_off_leaves_the_framerate_sources_unread():
    """A PC without games (Monitoring's "FPS" off): its FPS source is not even asked (on
    Windows, the admin helper), so nothing is said about it either."""
    class Fps:
        title, fps = "FPS", True
        def read(self):
            raise AssertionError("read although FPS is off")
    class Fine:
        title = "System"
        def read(self):
            return [{"id": "cpu:load", "group": "CPU", "name": "CPU", "unit": "%", "value": 1.0}], []
    assert Combined(Fps(), Fine()).read(fps=False) == ([{"id": "cpu:load", "group": "CPU", "name": "CPU", "unit": "%", "value": 1.0}], [])
    readings, notes = Combined(Fps(), Fine()).read()
    assert len(readings) == 1 and notes and notes[0].startswith("FPS:")


def test_an_application_with_a_port_is_ready_once_it_listens(cm):
    """An SSH tunnel: its process runs while it waits for the key, its port listens once connected."""
    from cyanmanager.core.models import AppDefinition, LaunchSpec, ProcessInfo
    svc, procs = cm.services.get(NAME), cm.platform.processes
    svc.APPS_FRESH = -1
    on = {"linux": True, "windows": True}
    cm.store.put_app(AppDefinition("Tunnel", launch={"linux": LaunchSpec(command=["x"], process="tunnel", port=2222)}, monitors=on))
    cm.store.put_app(AppDefinition("Plain", launch={"linux": LaunchSpec(command=["y"], process="plain")}, monitors=on))
    assert cm.store.get_app("Tunnel").launch["linux"].port == 2222      # kept through a save

    def state():
        return {a["name"]: (a["running"], a["ready"]) for a in svc.apps() if a["name"] in ("Tunnel", "Plain")}
    procs.ports.add(2222)                       # something else's: it is not running
    assert state() == {"Tunnel": (False, False), "Plain": (False, False)}
    procs.ports.clear()
    procs.process_list += [ProcessInfo(700, "tunnel", "", ()), ProcessInfo(701, "plain", "", ())]
    assert state() == {"Tunnel": (True, False), "Plain": (True, True)}
    procs.ports.add(2222)
    assert state()["Tunnel"] == (True, True)


def test_the_ports_listened_on_are_seen():
    from cyanmanager.platform.common.processes import PsutilProcesses
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        assert port not in PsutilProcesses().listening()
        s.listen()
        assert port in PsutilProcesses().listening()
