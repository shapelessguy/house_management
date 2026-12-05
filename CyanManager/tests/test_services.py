import time

from fastapi.testclient import TestClient

from cyanmanager.api.server import create_app
from cyanmanager.core.hotkeys import Binding


def wait_for(cond, timeout=2.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.01)
    return False


class Broken:
    name, description, default_enabled, available, running = "Broken", "fails", True, None, False

    def start(self):
        raise RuntimeError("no device")

    def stop(self):
        pass


def test_hotkeys_are_the_cores_turned_on_and_off_by_the_profile(cm):
    backend = cm.platform.hotkeys
    cm.hotkeys.put_bindings([Binding("F9", "ORDER")])
    cm.hotkeys.start()
    try:
        assert cm.hotkeys.running and set(backend.held.values()) == {"F9"}
        assert "Hotkeys" not in {s.name for s in cm.services.all()}

        cm.hotkeys.set_enabled(False)                         # off: every key let go, the bindings kept
        assert backend.held == {} and [b.keys for b in cm.hotkeys.bindings()] == ["F9"]
        assert cm.hotkeys.describe()[0]["status"] == "off"
        assert cm.store.section("hotkeys")["enabled"] is False

        cm.store.switch("other")                              # a profile that says nothing: on, nothing bound
        cm.hotkeys.put_bindings([Binding("F10", "ORDER")])
        assert wait_for(lambda: set(backend.held.values()) == {"F10"})
        cm.store.switch("default")                            # back to the one where they are off
        assert wait_for(lambda: backend.held == {})
    finally:
        cm.hotkeys.stop()
    assert not cm.hotkeys.running


def test_hotkeys_in_an_unknown_shape_are_an_error_not_overwritten(cm):
    cm.store.put_section("hotkeys", [{"keys": "F9", "action": "ORDER"}])
    with __import__("pytest").raises(ValueError, match="not"):
        cm.hotkeys.bindings()
    assert TestClient(create_app(cm)).get("/api/hotkeys").json()["error"]


class Counting:
    name, description, default_enabled, available = "Counting", "counts", True, None

    def __init__(self):
        self.running, self.starts, self.stops = False, 0, 0

    def start(self):
        self.running, self.starts = True, self.starts + 1

    def stop(self):
        if self.running:
            self.running, self.stops = False, self.stops + 1


def test_another_profile_restarts_every_service(cm):
    s = Counting()
    cm.services.register(s)
    cm.services.start_all()
    try:
        assert s.starts == 1
        cm.store.set_service("Counting", enabled=True)         # a change in the same profile: no restart
        time.sleep(0.1)
        assert (s.starts, s.stops) == (1, 0)
        cm.store.switch("other")                               # as the old CyanManager: stop all, start again
        assert wait_for(lambda: (s.starts, s.stops) == (2, 1) and s.running)
    finally:
        cm.services.stop_all()


def test_a_failing_service_is_reported_not_fatal(cm):
    cm.services.register(Broken())
    cm.services.start_all()
    try:
        rows = {r["name"]: r for r in cm.services.describe()}
        assert rows["Broken"]["error"] == "no device" and not rows["Broken"]["running"]
        assert rows["Desk"]["running"]
    finally:
        cm.services.stop_all()


def test_api_services(cm):
    cm.services.register(Counting())
    cm.services.start_all()
    try:
        c = TestClient(create_app(cm))
        one = lambda rows: next(r for r in rows if r["name"] == "Counting")
        assert one(c.get("/api/services").json())["running"] is True
        r = one(c.post("/api/services/Counting", json={"enabled": False}).json())
        assert r["enabled"] is False and r["running"] is False
        assert one(c.post("/api/services/Counting", json={"enabled": True}).json())["running"] is True
        assert c.post("/api/services/Nope", json={"enabled": True}).status_code == 404
    finally:
        cm.services.stop_all()


def test_api_hotkeys_on_off_and_keyboard(cm):
    cm.hotkeys.start()
    try:
        c = TestClient(create_app(cm))
        r = c.put("/api/hotkeys", json={"bindings": [{"keys": "F9", "action": "ORDER"}], "keyboard": "tkl"}).json()
        assert r["keyboard"] == "tkl" and r["enabled"] is True and r["bindings"][0]["status"] == "active"
        assert "96%" in r["keyboards"]
        r = c.put("/api/hotkeys", json={"enabled": False}).json()
        assert r["enabled"] is False and r["bindings"][0]["status"] == "off" and cm.platform.hotkeys.held == {}
        assert c.put("/api/hotkeys", json={"keyboard": "banana"}).status_code == 400
        assert c.put("/api/hotkeys", json={"enabled": True}).json()["bindings"][0]["status"] == "active"
    finally:
        cm.hotkeys.stop()
