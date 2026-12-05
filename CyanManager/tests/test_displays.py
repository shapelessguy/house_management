import pytest

from cyanmanager.core.displays import place_windows, unique_ids
from cyanmanager.core.models import Display, Rect, WindowInfo


def test_identical_monitors_numbered_left_to_right():
    ds = [Display("hkc", "DP-2", "HKC", Rect(1920, 0, 1920, 1080)),
          Display("hisense", "HDMI-A-3", "Hisense", Rect(3840, 0, 2560, 1440)),
          Display("hkc", "DP-4", "HKC", Rect(0, 0, 1920, 1080))]
    assert [(d.connector, d.id) for d in unique_ids(ds)] == [("DP-4", "hkc-1"), ("DP-2", "hkc-2"), ("HDMI-A-3", "hisense")]


def test_window_display_from_connector_else_centre():
    ds = unique_ids([Display("a", "DP-1", "A", Rect(0, 0, 100, 100)), Display("b", "DP-2", "B", Rect(100, 0, 100, 100))])
    w1 = WindowInfo("1", "t", "", 1, Rect(90, 0, 50, 50), connector="DP-1")   # centre on DP-2, OS says DP-1
    w2 = WindowInfo("2", "t", "", 1, Rect(120, 0, 50, 50))
    w3 = WindowInfo("3", "t", "", 1, Rect(500, 500, 10, 10))
    assert [w.display_id for w in place_windows([w1, w2, w3], ds)] == ["a", "b", None]


def test_primary_by_priority(cm):
    from fastapi.testclient import TestClient
    from cyanmanager.api.server import create_app
    from cyanmanager.core.store import ProfileError
    # a screen not connected is skipped: the first connected one becomes primary
    out = cm.set_primary("HECB350, DP-2")
    assert [d.connector for d in out if d.primary] == ["DP-2"]
    cm.set_primary(["dp1"])
    assert [d.connector for d in cm.displays() if d.primary] == ["DP-1"]
    with pytest.raises(ProfileError):
        cm.set_primary("nothing")
    c = TestClient(create_app(cm))
    assert c.put("/api/displays/primary", json={"screens": ["DP-2"]}).status_code == 200
    assert c.put("/api/displays/primary", json={"screens": ["x"]}).status_code == 400
