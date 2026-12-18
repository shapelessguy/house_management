import pytest

from cyanmanager.core.store import ProfileError
from cyanmanager.core.models import AppPlacement, Rect, WindowState


def test_capture_then_apply_puts_windows_back(cm):
    cm.app_from_window("w1")            # Firefox: maximized, screen 1, desktop 1
    cm.app_from_window("w2")            # Konsole: screen 2
    assert sorted(cm.capture_layout()) == ["Firefox", "Konsole"]
    k = cm.store.get_app("Konsole").placement_on("linux")
    assert k.display_id == "acme-a24-2" and k.rect == Rect(80, 100, 900, 600) and k.state == WindowState.NORMAL

    # moved around by hand...
    cm.set_window("w2", Rect(0, 0, 300, 300))
    cm.send_to_desktop("w2", 2)
    report = cm.apply_layout()
    assert sorted(report["moved"]) == ["Firefox", "Konsole"] and not report["failed"]
    w2 = next(w for s in cm.scan().apps for w in s.windows if w.id == "w2")
    assert w2.rect == Rect(2000, 100, 900, 600) and w2.display_id == "acme-a24-2"


def test_apply_creates_missing_desktops_and_skips_stopped_apps(cm):
    cm.app_from_window("w2")
    cm.set_placement("Konsole", AppPlacement("acme-a24-1", Rect(10, 20, 800, 500), desktops=(1, 4)))
    cm.store.put_app(cm.store.get_app("Konsole").__class__("Stopped", placements={"linux": AppPlacement("x", Rect(0, 0, 9, 9))}))
    report = cm.apply_layout()
    assert report["created_desktops"] == [3, 4] and report["moved"] == ["Konsole"]
    assert report["skipped"] == ["Stopped: not running"]
    s = cm.scan()
    w2 = next(w for a in s.apps for w in a.windows if w.id == "w2")
    ids = {d.number: d.id for d in s.desktops}
    assert w2.desktop_ids == (ids[1], ids[4]) and w2.rect == Rect(10, 20, 800, 500)


def test_missing_display_falls_back_to_primary(cm):
    cm.app_from_window("w2")
    cm.set_placement("Konsole", AppPlacement("gone", Rect(1500, 900, 800, 500), desktops=()))
    report = cm.apply_layout()
    assert "primary screen" in report["moved"][0]
    w2 = next(w for a in cm.scan().apps for w in a.windows if w.id == "w2")
    assert w2.rect == Rect(1120, 580, 800, 500) and w2.desktop_ids == ()   # kept inside the screen, all desktops


def test_disabled_placement_not_applied(cm):
    cm.app_from_window("w2")
    cm.set_placement("Konsole", AppPlacement("acme-a24-1", Rect(0, 0, 100, 100), enabled=False))
    assert cm.apply_layout()["moved"] == []


def test_capture_keeps_every_desktop_and_reads_old_single_desktop(cm):
    cm.app_from_window("w1")
    cm.send_to_desktop("w1", [1, 2])
    cm.capture_layout()
    assert cm.store.get_app("Firefox").placement_on("linux").desktops == (1, 2)
    old = {"desktop": 3, "display_id": "a", "rect": {"x": 0, "y": 0, "width": 1, "height": 1}}
    assert AppPlacement.from_dict(old).desktops == (3,)
    assert AppPlacement.from_dict({**old, "desktop": None}).all_desktops


def test_on_top_is_captured_saved_and_applied(cm):
    cm.app_from_window("w2")
    cm.set_window("w2", on_top=True)
    cm.capture_layout(["Konsole"])
    p = cm.store.get_app("Konsole").placement_on("linux")
    assert p.on_top and AppPlacement.from_dict(p.to_dict()).on_top
    assert not AppPlacement.from_dict({"display_id": "x", "rect": {"x": 0, "y": 0, "width": 1, "height": 1}}).on_top

    cm.set_window("w2", on_top=False)
    cm.apply_layout(["Konsole"])
    assert next(w for a in cm.scan().apps for w in a.windows if w.id == "w2").on_top


def test_an_application_made_from_a_window_is_placed_where_the_window_is(cm):
    p = cm.app_from_window("w2").placement_on("linux")
    assert p is not None and p.display_id == "acme-a24-2" and p.rect == Rect(80, 100, 900, 600)
    assert cm.store.get_app("Konsole").placement_on("linux") == p


def test_layout_sees_apps_known_only_by_their_installed_entry(cm):
    """As VS Code elevated on Windows: its window does not say the entry's id, only the
    program the entry runs does. Apply and capture must find it as the scan does."""
    from cyanmanager.core.models import AppDefinition, LaunchSpec, ProcessInfo, WindowInfo
    cm.platform.processes.process_list.append(ProcessInfo(400, "kcalc", "/usr/bin/kcalc", ("/usr/bin/kcalc",)))
    cm.platform.desktop.window_list.append(WindowInfo("w4", "KCalc", "kcalc", 400, Rect(5, 5, 300, 300), "DP-1"))
    cm.store.put_app(AppDefinition("KCalc", launch={"linux": LaunchSpec(entry="org.kde.kcalc")},
                                   placements={"linux": AppPlacement("acme-a24-1", Rect(50, 60, 400, 400), desktops=())}))
    assert any(a.windows for a in cm.scan().apps if a.name == "KCalc")
    assert cm.apply_layout()["moved"] == ["KCalc"]
    assert cm.capture_layout(["KCalc"]) == ["KCalc"]


def test_a_closed_placement_closes_the_windows_when_applied(cm):
    from cyanmanager.core.models import WindowState
    cm.app_from_window("w2")
    cm.set_placement("Konsole", AppPlacement("acme-a24-1", Rect(10, 20, 800, 500), state=WindowState.CLOSED))
    assert AppPlacement.from_dict(cm.store.get_app("Konsole").placement_on("linux").to_dict()).state == WindowState.CLOSED
    report = cm.apply_layout()
    assert report["closed"] == ["Konsole"] and report["moved"] == [] and report["failed"] == []
    assert all(w.id != "w2" for a in cm.scan().apps for w in a.windows)


def test_a_monitor_profile_has_its_own_layout(cm):
    cm.app_from_window("w2")                                    # Konsole: screen 2, in the default layout
    cm.devices.save_monitor_profile("Work")
    with pytest.raises(ProfileError):
        cm.create_layout("Gaming")                              # no such monitor profile
    assert cm.create_layout("work") == "Work" and cm.layouts() == ["Work"]
    default = cm.store.get_app("Konsole").placement_on("linux")
    assert cm.store.get_app("Konsole").placement_on("linux@Work") == default     # a copy to start from

    cm.set_placement("Konsole", AppPlacement("acme-a24-1", Rect(10, 20, 800, 500)), "Work")
    assert cm.store.get_app("Konsole").placement_on("linux") == default         # the default one untouched
    assert cm.active_layout() is None                                           # Work not applied yet
    cm.apply_layout()
    w2 = next(w for s in cm.scan().apps for w in s.windows if w.id == "w2")
    assert w2.display_id == "acme-a24-2"

    cm.monitor_profile_applied = lambda name: cm._set_local(monitor_profile=name)   # not its layout later
    cm.devices.apply_monitor_profile("Work")
    assert cm.active_layout() == "Work"
    cm.apply_layout()
    w2 = next(w for s in cm.scan().apps for w in s.windows if w.id == "w2")
    assert w2.display_id == "acme-a24-1" and w2.rect == Rect(10, 20, 800, 500)

    with pytest.raises(ProfileError):
        cm.delete_layout("default")
    cm.devices.delete_monitor_profile("Work")                   # its layout with it
    assert cm.layouts() == [] and cm.active_layout() is None
    assert "linux@Work" not in cm.store.get_app("Konsole").placements
