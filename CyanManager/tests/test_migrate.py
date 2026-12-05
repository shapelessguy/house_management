import json

from cyanmanager.core.linking import link_installed
from cyanmanager.platform.windows.legacy import upgrade_app, upgrade_profile
from cyanmanager.core.models import AppDefinition, InstalledApp
from cyanmanager.core.store import ProfileStore

OLD = {
    "Thunderbird": {"window_kw": [], "excluded_kw": [], "window_props": {"monitor_id": "HKC2413", "x": 1, "y": 2,
                    "width": 3, "height": 4, "win_state": "normal", "order": True},
                    "proc_name": "thunderbird.exe", "proc_type": "exe", "path": "app:Thunderbird",
                    "arguments": "", "runas": False, "startup": True},
    "AndroidSync": {"window_kw": [], "excluded_kw": [], "proc_name": "cyanSync.py", "proc_type": "python",
                    "path": "C:/x/tools/cyanSync/cyanSync.py", "arguments": "Android_sync", "runas": False, "startup": True},
    "Whatsapp": {"window_kw": ["WhatsApp Web"], "excluded_kw": [], "proc_name": "", "proc_type": "chrome",
                 "path": "C:/Program Files/Google/Chrome/Application/chrome_proxy.exe",
                 "arguments": "--profile-directory=Default --app-id=abc", "runas": False, "startup": False},
}


def test_old_entries_become_their_windows_half():
    t = AppDefinition.from_dict("Thunderbird", upgrade_app(OLD["Thunderbird"]))
    assert t.launch["windows"].process == "thunderbird.exe" and t.launch["windows"].entry == "Thunderbird"
    assert t.startup and t.extra["legacy_window_props"]["monitor_id"] == "HKC2413" and "linux" not in t.match
    s = AppDefinition.from_dict("AndroidSync", upgrade_app(OLD["AndroidSync"]))
    assert s.launch["linux"].command == ["python3", "cyanSync.py", "Android_sync"]
    assert s.launch["windows"].command == ["python", "C:/x/tools/cyanSync/cyanSync.py", "Android_sync"]
    w = AppDefinition.from_dict("Whatsapp", upgrade_app(OLD["Whatsapp"]))
    assert w.launch["windows"].process == "chrome.exe" and w.match["windows"].title == "WhatsApp Web"
    assert w.launch["windows"].command[1:] == ["--profile-directory=Default", "--app-id=abc"]


def test_new_entries_untouched():
    new = AppDefinition("X").to_dict()
    assert upgrade_app(new) is new


def test_link_by_start_menu_name():
    t = AppDefinition.from_dict("Thunderbird", upgrade_app(OLD["Thunderbird"]))
    assert link_installed(t, "linux", [InstalledApp("net.thunderbird.Thunderbird", "Thunderbird")])
    assert t.match["linux"].app_id == "net.thunderbird.Thunderbird" and t.launch["linux"].entry == "net.thunderbird.Thunderbird"
    assert not link_installed(t, "linux", [InstalledApp("other", "Thunderbird")])   # already set up


def test_old_profile_file_read_as_is(tmp_path):
    (tmp_path / "configurations").mkdir()
    (tmp_path / "configurations" / "EVA.json").write_text(json.dumps({"applications": OLD, "hotkeys": [1]}))
    (tmp_path / "profile.txt").write_text("EVA\n")
    store = ProfileStore(tmp_path, upgrade_profile)
    assert store.profile == "EVA" and [a.name for a in store.list_apps()] == ["AndroidSync", "Thunderbird", "Whatsapp"]
    store.put_apps([])
    saved = json.loads((tmp_path / "configurations" / "EVA.json").read_text())
    assert saved["hotkeys"] == [1] and "match" in saved["applications"]["Thunderbird"]


def test_a_matcher_that_held_the_program_gives_it_to_launch():
    e = upgrade_app({"match": {"windows": {"process": "x.exe", "cmdline_contains": "sync.py phone", "title": "a"},
                               "linux": {"cmdline_contains": "sync.py phone"}}})
    a = AppDefinition.from_dict("S", e)
    assert a.launch["windows"].process == "x.exe" and a.launch["windows"].command == ["python", "sync.py", "phone"]
    assert a.launch["linux"].command == ["python3", "sync.py", "phone"] and a.match["windows"].title == "a"
