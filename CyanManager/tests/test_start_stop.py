from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from cyanmanager.api.server import create_app
from cyanmanager.core.models import AppDefinition, LaunchSpec, Matcher
from cyanmanager.core.store import ProfileError


def test_start_uses_the_start_fields_else_the_installed_entry(cm):
    cm.store.put_app(AppDefinition("Sync", launch={"linux": LaunchSpec(command=["python3", "cyanBackup.py"])}))
    cm.store.put_app(AppDefinition("Calc", match={"linux": Matcher(app_id="org.kde.kcalc")}))
    cm.store.put_app(AppDefinition("Nothing", match={"linux": Matcher(title="nope")}))
    assert cm.start_app("Sync").command == ["python3", "cyanBackup.py"]
    assert cm.start_app("Calc").entry == "org.kde.kcalc"
    with pytest.raises(ProfileError):
        cm.start_app("Nothing")
    assert len(cm.platform.launcher.launched) == 2


def test_stop_closes_the_windows_then_ends_what_is_left(cm):
    cm.store.put_app(AppDefinition("Konsole", match={"linux": Matcher(app_id="org.kde.konsole")}))
    r = cm.stop_app("Konsole", grace=0.3)
    assert r == {"closed": 1, "terminated": [200], "left": []}
    assert not next(a for a in cm.scan().apps if a.name == "Konsole").running
    assert cm.stop_app("Konsole") == {"closed": 0, "terminated": [], "left": []}   # already down


def test_running_in_the_tray_is_found_by_its_program_and_not_started_twice(cm):
    from cyanmanager.core.models import ProcessInfo
    cm.platform.processes.process_list.append(ProcessInfo(400, "SVPManager", "/opt/svp/SVPManager", ("/opt/svp/SVPManager",)))
    cm.store.put_app(AppDefinition("SVP", match={"linux": Matcher(app_id="SVPManager")},
                                   launch={"linux": LaunchSpec(command=["/opt/svp/SVPManager", "-activate"])}))
    st = next(a for a in cm.scan().apps if a.name == "SVP")
    assert st.running and st.pids == (400,) and not st.windows
    with pytest.raises(ProfileError, match="already running"):
        cm.start_app("SVP")
    assert cm.stop_app("SVP") == {"closed": 0, "terminated": [400], "left": []}


def test_api_start_stop(cm):
    cm.store.put_app(AppDefinition("Konsole", match={"linux": Matcher(app_id="org.kde.konsole")}))
    cm.store.put_app(AppDefinition("Calc", match={"linux": Matcher(app_id="org.kde.kcalc")}))
    c = TestClient(create_app(cm))
    assert c.post("/api/applications/Calc/start").json()["started"]["entry"] == "org.kde.kcalc"
    assert c.post("/api/applications/Konsole/start").status_code == 400   # already running
    assert c.post("/api/applications/Konsole/stop").status_code == 200
    assert c.post("/api/applications/Nope/start").status_code == 400


def test_a_started_application_goes_where_the_layout_says_once_its_window_shows(cm):
    import time
    from cyanmanager.core.models import AppPlacement, Rect, WindowInfo, WindowState
    cm.place_timeout, cm.place_settle = 5.0, 0.0
    d2 = cm.platform.desktop.display_list[0]
    cm.store.put_app(AppDefinition("Calc", match={"linux": Matcher(app_id="org.kde.kcalc")},
                                   placements={"linux": AppPlacement(d2.id, Rect(10, 20, 400, 300), desktops=(2,))}))
    cm.start_app("Calc")
    time.sleep(0.3)                     # the program takes a moment to show its window
    cm.platform.desktop.window_list.append(WindowInfo("w9", "KCalc", "org.kde.kcalc", 900, Rect(0, 0, 300, 200), "DP-1"))
    deadline = time.monotonic() + 4
    while time.monotonic() < deadline:
        w = next(x for x in cm.platform.desktop.window_list if x.id == "w9")
        if w.rect == Rect(d2.rect.x + 10, 20, 400, 300):
            break
        time.sleep(0.1)
    assert w.rect == Rect(d2.rect.x + 10, 20, 400, 300) and w.desktop_ids == ("vd-b",) and w.state == WindowState.NORMAL


def test_a_window_shown_after_a_splash_that_closes_is_placed_too(cm):
    """Steam: a small updater window first, gone a moment later, then the real one."""
    import time
    from cyanmanager.core.models import AppPlacement, Rect, WindowInfo
    cm.place_timeout, cm.place_settle, cm.place_follow, cm.place_poll = 5.0, 0.0, 3.0, 0.05
    d = cm.platform.desktop.display_list[0]
    want = Rect(d.rect.x + 10, 20, 400, 300)
    cm.store.put_app(AppDefinition("Calc", match={"linux": Matcher(app_id="org.kde.kcalc")},
                                   placements={"linux": AppPlacement(d.id, Rect(10, 20, 400, 300), desktops=(2,))}))
    wl = cm.platform.desktop.window_list
    cm.start_app("Calc")
    wl.append(WindowInfo("splash", "Updating", "org.kde.kcalc", 900, Rect(0, 0, 100, 50), "DP-1"))

    def wait_for(wid):
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            w = next(x for x in wl if x.id == wid)
            if w.rect == want:
                return w
            time.sleep(0.05)
        return w
    assert wait_for("splash").rect == want
    wl[:] = [x for x in wl if x.id != "splash"]
    wl.append(WindowInfo("main", "KCalc", "org.kde.kcalc", 900, Rect(0, 0, 300, 200), "DP-1"))
    w = wait_for("main")
    assert w.rect == want and w.desktop_ids == ("vd-b",)
    # moved by hand, then another window of it shows (a dialog): the moved one stays where it was put
    moved = Rect(d.rect.x + 50, 60, 400, 300)
    wl[:] = [x if x.id != "main" else replace(x, rect=moved) for x in wl]
    wl.append(WindowInfo("dialog", "Friends", "org.kde.kcalc", 900, Rect(0, 0, 200, 100), "DP-1"))
    time.sleep(0.6)
    assert next(x for x in wl if x.id == "main").rect == moved


def test_an_application_with_a_stop_command_is_stopped_by_it_not_ended(cm):
    """wsl --shutdown and the like: Stop runs the command and waits for the application to be
    down; its processes are not ended. Saved only when set."""
    from cyanmanager.core.models import ProcessInfo
    procs = cm.platform.processes.process_list
    procs.append(ProcessInfo(500, "vmmemWSL", "", ()))
    spec = LaunchSpec(command=["wsl.exe", "-d", "Ubuntu", "--exec", "sleep", "infinity"], process="vmmemWSL",
                      stop=["wsl.exe", "--shutdown"])
    cm.store.put_app(AppDefinition("WSL", launch={"linux": spec}))
    assert cm.store.get_app("WSL").launch["linux"].stop == ["wsl.exe", "--shutdown"]   # kept through a save

    launch = cm.platform.launcher.launch
    def run(s):                     # the stop command takes the VM down
        if s.command == ["wsl.exe", "--shutdown"]:
            procs[:] = [p for p in procs if p.pid != 500]
        return launch(s)
    cm.platform.launcher.launch = run
    r = cm.stop_app("WSL")
    assert r == {"closed": 0, "terminated": [], "left": [], "stop": ["wsl.exe", "--shutdown"]}
    assert cm.platform.launcher.launched[-1].command == ["wsl.exe", "--shutdown"]
    assert not next(a for a in cm.scan().apps if a.name == "WSL").running


def test_a_stop_command_that_does_not_take_it_down_says_what_is_left(cm):
    from cyanmanager.core.models import ProcessInfo
    cm.platform.processes.process_list.append(ProcessInfo(501, "stubborn", "", ()))
    cm.store.put_app(AppDefinition("Stubborn", launch={"linux": LaunchSpec(command=["x"], process="stubborn", stop=["true"])}))
    cm.stop_wait = 0.3
    assert cm.stop_app("Stubborn")["left"] == [501]


def test_the_stop_command_is_not_written_when_empty():
    assert "stop" not in LaunchSpec(command=["x"]).to_dict() and "port" not in LaunchSpec(command=["x"]).to_dict()
    assert LaunchSpec.from_dict({"command": ["x"], "stop": ["y", "--close"]}).stop == ["y", "--close"]
