import json
import time

import pytest
from fastapi.testclient import TestClient

from cyanmanager.api.server import create_app
from cyanmanager.services.hotkeys import Binding
from cyanmanager.services.hotkeys.keys import Chord, ChordError
from cyanmanager.platform.windows.keys import from_vk as from_windows, to_vk
from cyanmanager.platform.windows.legacy import upgrade_hotkey


def wait_for(cond, timeout=2.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.01)
    return False


def test_chord_parse_and_format():
    assert str(Chord.parse("alt + ctrl + num6")) == "Ctrl+Alt+Num6"
    assert str(Chord.parse("Win+f1")) == "Meta+F1"
    assert Chord.parse("Ctrl+Shift+A").slug == "ctrl_shift_a"
    for bad in ("", "Ctrl+", "Ctrl++", "Hyper+A", "Ctrl+Banana"):
        with pytest.raises(ChordError):
            Chord.parse(bad)


def test_old_windows_hotkeys_upgrade():
    assert from_windows(102, 3) == Chord("Num6", frozenset({"Ctrl", "Alt"}))
    assert upgrade_hotkey({"key": 175, "modifiers": 0, "function": "VOLUME_UP"}) == \
        {"keys": "VolumeUp", "action": "VOLUME_UP", "args": {}, "enabled": True}
    assert upgrade_hotkey({"key": 7, "modifiers": 0, "function": "X"})["keys"] == "VK7"
    assert to_vk(Chord.parse("Ctrl+Alt+Num6")) == (102, 3)


def test_old_profile_hotkeys_read(tmp_path):
    from cyanmanager.build import build
    from cyanmanager.platform.fake import create
    (tmp_path / "configurations").mkdir()
    (tmp_path / "configurations" / "default.json").write_text(json.dumps(
        {"applications": {}, "hotkeys": [{"key": 112, "modifiers": 2, "function": "ORDER"}]}))
    cm = build(create(tmp_path))
    assert [b.keys for b in cm.services.get("Hotkeys").bindings()] == ["Ctrl+F1"]


def test_service_grabs_enabled_known_bindings_and_runs_them(cm):
    backend = cm.platform.backends["Hotkeys"]
    calls = []
    cm.apply_layout = lambda names=None: calls.append(names) or {}
    cm.services.get("Hotkeys").put_bindings([
        Binding("Ctrl+Alt+Num6", "ORDER"),
        Binding("Num1", "NO_SUCH_ACTION"),                  # not in this version: not grabbed
        Binding("Num2", "ORDER", enabled=False),
        Binding("Meta+L", "ORDER"),                         # taken by the OS
        Binding("Num3", "ORDER_APP"),                       # missing its argument
    ])
    cm.services.get("Hotkeys").start()
    try:
        assert set(backend.held.values()) == {"Ctrl+Alt+Num6"}
        st = {b["keys"]: b["status"] for b in cm.services.get("Hotkeys").describe()}
        assert st == {"Ctrl+Alt+Num6": "active", "Num1": "no_action", "Num2": "off",
                      "Meta+L": "taken", "Num3": "bad_args"}
        assert backend.press("Ctrl+Alt+Num6")
        assert wait_for(lambda: calls == [None])

        # a change of the profile's hotkeys is grabbed at once
        cm.services.get("Hotkeys").put_bindings([Binding("F9", "ORDER_APP", {"app": "Firefox"})])
        assert wait_for(lambda: set(backend.held.values()) == {"F9"})
        backend.press("F9")
        assert wait_for(lambda: calls == [None, ["Firefox"]])
    finally:
        cm.services.get("Hotkeys").stop()
    assert backend.held == {}


def test_api_hotkeys(cm):
    cm.services.get("Hotkeys").start()
    try:
        c = TestClient(create_app(cm))
        r = c.put("/api/hotkeys", json={"bindings": [{"keys": "ctrl+f2", "action": "SWITCH_DESKTOP",
                                                       "args": {"number": "2"}}]})
        assert r.status_code == 200, r.text
        data = r.json()
        assert data["bindings"][0]["keys"] == "Ctrl+F2" and data["bindings"][0]["status"] == "active"
        assert "SWITCH_DESKTOP" in {a["name"] for a in data["actions"]}
        assert c.post("/api/hotkeys/press", json={"keys": "Ctrl+F2"}).json() == {"bindings": 1}
        assert wait_for(lambda: cm.scan().current_desktop == "vd-b")
        assert c.post("/api/hotkeys/run", json={"action": "SWITCH_DESKTOP", "args": {"number": 1}}).status_code == 200
        assert c.post("/api/hotkeys/run", json={"action": "NOPE"}).status_code == 400
    finally:
        cm.services.get("Hotkeys").stop()


def test_kde_keeps_what_it_could_not_give_back(tmp_path):
    """At logout kglobalaccel may be gone before CyanManager: Plasma's volume keys it borrowed
    stay in the record, given back by the next run, not forgotten."""
    import asyncio
    pytest.importorskip("dbus_next")
    from cyanmanager.platform.linux_kde.borrowed import Borrowed
    from cyanmanager.platform.linux_kde.hotkeys import KdeHotkeys
    b = Borrowed(tmp_path / "borrowed.json")
    aid = ["kmix", "increase_volume", "Audio Volume", "Increase Volume"]
    b.keep("kglobalaccel/kmix/increase_volume", {"id": aid, "keys": [16777330]})
    h = KdeHotkeys(borrowed=b)
    calls = []

    async def gone(member, *a, **k):
        raise RuntimeError("kglobalaccel setForeignShortcut: UnknownObject")

    async def there(member, signature="", body=(), **k):
        calls.append((member, list(body)))
        return []
    h._call = gone
    asyncio.run(h._give_back())
    assert b.keys("kglobalaccel/") == ["kglobalaccel/kmix/increase_volume"]     # kept
    h._call = there
    asyncio.run(h._give_back())
    assert calls == [("setForeignShortcut", [aid, [16777330]])] and b.keys("kglobalaccel/") == []
