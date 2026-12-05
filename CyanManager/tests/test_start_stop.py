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
                                   placement=AppPlacement(d2.id, Rect(10, 20, 400, 300), desktops=(2,))))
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
