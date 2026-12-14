import json

import pytest

from cyanmanager.core.models import AppDefinition, Matcher
from cyanmanager.core.store import ProfileError, ProfileStore


def test_scan_with_empty_profile_lists_every_window(cm):
    r = cm.scan()
    assert r.apps == () and len(r.unmatched_windows) == 3
    assert [d.id for d in r.displays] == ["acme-a24-1", "acme-a24-2"]
    assert {w.id: w.display_id for w in r.unmatched_windows} == {"w1": "acme-a24-1", "w2": "acme-a24-2", "w3": "acme-a24-1"}


def test_app_from_window_uses_installed_entry(cm):
    app = cm.app_from_window("w1")
    assert app.name == "Firefox"
    assert app.match == {} and app.launch["linux"].entry == "org.mozilla.firefox"   # its windows come with the entry
    s = {a.name: a for a in cm.scan().apps}["Firefox"]
    assert s.running and s.pids == (100,) and [w.id for w in s.windows] == ["w1"]


def test_app_from_window_without_app_id_is_its_command_line(cm):
    app = cm.app_from_window("w3", name="cyanSync phone")
    assert app.match == {} and app.launch["linux"].command == ["python3", "/home/u/cyanSync/cyanSync.py", "phone"]
    s = {a.name: a for a in cm.scan().apps}["cyanSync phone"]
    assert s.pids == (300,) and [w.id for w in s.windows] == ["w3"]


def test_name_taken(cm):
    cm.app_from_window("w1")
    assert cm.app_from_window("w1", save=False).name == "Firefox (2)"
    with pytest.raises(ProfileError):
        cm.app_from_window("w2", name="Firefox")


def test_store_round_trip_keeps_unknown_keys(tmp_path):
    store = ProfileStore(tmp_path)
    app = AppDefinition("X", match={"linux": Matcher(app_id="x")}, extra={"placements": {"1": {"display": "a"}}})
    store.put_app(app)
    raw = json.loads((tmp_path / "configurations" / "default.json").read_text())
    raw["services"] = {"keep": True}
    (tmp_path / "configurations" / "default.json").write_text(json.dumps(raw))
    store = ProfileStore(tmp_path)
    assert store.get_app("X").extra == {"placements": {"1": {"display": "a"}}}
    store.put_app(store.get_app("X"), old_name="X")
    assert json.loads((tmp_path / "configurations" / "default.json").read_text())["services"] == {"keep": True}


def test_rename_and_profiles(tmp_path):
    store = ProfileStore(tmp_path)
    store.put_app(AppDefinition("A"))
    store.put_app(AppDefinition("B"), old_name="A")
    assert [a.name for a in store.list_apps()] == ["B"]
    store.switch("work")
    assert store.list_apps() == [] and ProfileStore(tmp_path).profile == "work"
    with pytest.raises(ProfileError):
        store.switch("../etc")


def test_web_apps_of_one_browser_keep_their_own_windows(cm):
    """Two web apps in one browser: entries with no command, windows naming their entry. Added
    from its window, the first must not claim the browser's process, or it takes the other's window."""
    from cyanmanager.core.models import InstalledApp, ProcessInfo, Rect, WindowInfo
    cm.platform.catalog.apps += [InstalledApp("Chrome._crx_house", "Cyan House"),
                                 InstalledApp("Chrome._crx_whatsapp", "WhatsApp Web")]
    cm.platform.processes.process_list.append(ProcessInfo(500, "chrome.exe", "/opt/chrome/chrome", ("/opt/chrome/chrome",)))
    cm.platform.desktop.window_list += [
        WindowInfo("h1", "Cyan House", "Chrome._crx_house", 500, Rect(0, 0, 800, 600), "DP-1"),
        WindowInfo("wa", "WhatsApp Web", "Chrome._crx_whatsapp", 500, Rect(10, 10, 800, 600), "DP-1")]
    cm.installed_apps(refresh=True)
    house = cm.app_from_window("h1")
    assert house.launch["linux"].entry == "Chrome._crx_house" and house.launch["linux"].process == ""
    cm.app_from_window("wa")
    got = {a.name: [w.id for w in a.windows] for a in cm.scan().apps}
    assert got == {"Cyan House": ["h1"], "WhatsApp Web": ["wa"]}


def test_app_known_only_by_its_entry_is_set_up(cm):
    """A web app's entry names no program: its windows are found by the entry's id, so it is set up."""
    from cyanmanager.core.models import InstalledApp, LaunchSpec
    cm.platform.catalog.apps.append(InstalledApp("Chrome._crx_house", "Cyan House"))
    cm.installed_apps(refresh=True)
    cm.store.put_app(AppDefinition("Cyan House", launch={"linux": LaunchSpec(entry="Chrome._crx_house")}))
    cm.store.put_app(AppDefinition("Nothing"))
    got = {a.name: a.configured for a in cm.scan().apps}
    assert got == {"Cyan House": True, "Nothing": False}


def test_placement_and_startup_are_each_oses_own_and_old_profiles_give_each_os_a_copy():
    from cyanmanager.core.models import AppDefinition
    old = {"launch": {"linux": {"command": ["a"]}, "windows": {"command": ["a.exe"]}}, "startup": True,
           "placement": {"display_id": "s1", "rect": {"x": 1, "y": 2, "width": 3, "height": 4}, "desktops": [2]}}
    app = AppDefinition.from_dict("A", old)
    assert app.startup_on("linux") and app.startup_on("windows")
    assert app.placement_on("linux").desktops == (2,) and app.placement_on("windows").display_id == "s1"
    # set apart from then on
    app.set_startup("windows", False)
    app.set_placement("linux", None)
    again = AppDefinition.from_dict("A", app.to_dict())
    assert again.startup_on("linux") and not again.startup_on("windows")
    assert again.placement_on("linux") is None and again.placement_on("windows").rect.x == 1
    assert again.to_dict()["startup"] == {"linux": True, "windows": False}
    # no program for any OS yet: one for every OS ("*") until one gets its own
    bare = AppDefinition.from_dict("B", {"placement": old["placement"]})
    assert bare.placement_on("linux") is not None and bare.placement_on("windows") is not None
    bare.set_placement("linux", None)
    assert bare.placement_on("linux") is None and bare.placement_on("windows") is not None


def test_show_in_monitoring_is_per_os():
    from cyanmanager.core.models import AppDefinition
    old = AppDefinition.from_dict("A", {"launch": {"linux": {}, "windows": {}}, "monitor": True})
    assert old.monitor_on("linux") and old.monitor_on("windows")      # saved before: each OS its own copy
    old.set_monitor("windows", False)
    back = AppDefinition.from_dict("A", old.to_dict())
    assert back.monitor_on("linux") and not back.monitor_on("windows")
    assert not AppDefinition.from_dict("B", {}).monitor_on("linux")
