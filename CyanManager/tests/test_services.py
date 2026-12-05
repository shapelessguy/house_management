import time

from fastapi.testclient import TestClient

from cyanmanager.api.server import create_app
from cyanmanager.services.hotkeys import Binding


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


def test_hotkeys_run_as_a_service_and_follow_the_profile(cm):
    backend = cm.platform.backends["Hotkeys"]
    cm.services.get("Hotkeys").put_bindings([Binding("F9", "ORDER")])
    cm.services.start_all()
    try:
        assert cm.services.get("Hotkeys").running and set(backend.held.values()) == {"F9"}

        cm.services.set_enabled("Hotkeys", False)            # off: stopped, keys let go
        assert not cm.services.get("Hotkeys").running and backend.held == {}
        assert cm.store.get_services() == {"Hotkeys": {"enabled": False}}

        cm.store.switch("other")                              # a profile that says nothing: on by default
        assert wait_for(lambda: cm.services.get("Hotkeys").running)
        cm.store.switch("default")                            # back to the one where it is off
        assert wait_for(lambda: not cm.services.get("Hotkeys").running)
    finally:
        cm.services.stop_all()
    assert not cm.services.get("Hotkeys").running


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
        cm.store.set_service("Hotkeys", enabled=True)          # a change in the same profile: no restart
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
        assert rows["Hotkeys"]["running"]
    finally:
        cm.services.stop_all()


def test_api_services(cm):
    cm.services.start_all()
    try:
        c = TestClient(create_app(cm))
        hk = lambda rows: next(r for r in rows if r["name"] == "Hotkeys")
        assert hk(c.get("/api/services").json())["running"] is True
        r = hk(c.post("/api/services/Hotkeys", json={"enabled": False}).json())
        assert r["enabled"] is False and r["running"] is False
        assert c.get("/api/hotkeys").json()["enabled"] is False
        assert hk(c.post("/api/services/Hotkeys", json={"enabled": True}).json())["running"] is True
        assert c.post("/api/services/Nope", json={"enabled": True}).status_code == 404
    finally:
        cm.services.stop_all()
