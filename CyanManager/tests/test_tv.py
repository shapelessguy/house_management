"""The TV service (services/tv): its state and power, against a made-up TV client."""
from cyanmanager.services.tv.service import TvService


class FakeTv:
    def __init__(self, state):
        self.state, self.keys, self.is_connected = state, [], True

    def send_key(self, key):
        self.keys.append(key)

    def get_sources(self, timeout=5):
        self.asked = getattr(self, "asked", 0) + 1
        return [{"sourceid": "4", "sourcename": "HDMI 1", "displayname": "PC"}, {"sourceid": 1, "sourcename": "TV"}]

    client_id = "me"

    def _publish(self, topic, payload):
        self.published = (topic, payload)
        return True

    def needs_authentication(self):
        return False

    def disconnect(self):
        self.is_connected = False


def service(cm, monkeypatch, port_open=True, raw=None):
    s = TvService(cm)
    s._running, s._reachable = True, port_open
    fake = FakeTv(raw)
    s._tv = fake if port_open else None
    monkeypatch.setattr(s, "_port_open", lambda: port_open)
    monkeypatch.setattr(s, "_connected", lambda: fake)
    return s, fake


def test_state_on_standby_off(cm, monkeypatch):
    s, _ = service(cm, monkeypatch, raw={"statetype": "sourceswitch", "sourcename": "HDMI1"})
    assert s.state()["state"] == "on" and s.state()["source"] == "HDMI1"
    s, _ = service(cm, monkeypatch, raw={"statetype": "fake_sleep_0"})
    assert s.state()["state"] == "standby"
    s, _ = service(cm, monkeypatch, port_open=False)
    assert s.state()["state"] == "off"


def test_power_sends_the_toggle_only_when_it_changes_something(cm, monkeypatch):
    s, tv = service(cm, monkeypatch, raw={"statetype": "sourceswitch"})
    s.power_on()
    assert tv.keys == []                    # already on
    s.toggle()
    assert tv.keys == ["KEY_POWER"]         # on: off
    s, tv = service(cm, monkeypatch, raw={"statetype": "fake_sleep_0"})
    s.power_off()
    assert tv.keys == []                    # already in standby
    s.toggle()
    assert tv.keys == ["KEY_POWER"]         # standby: on


def test_its_state_is_in_cyanhouses_info(cm):
    info = cm.services.get("API Server").info()
    assert "tv" in info and info["tv"]["state"] == "unknown"     # the service is not running here


class FakeCyanHouse:
    def __init__(self):
        self.sent = []

    def send(self, topic, command, wait=False):
        self.sent.append((topic, command))


def test_without_the_network_power_goes_to_the_ir_remote(cm, monkeypatch):
    house = FakeCyanHouse()
    real_get = cm.services.get
    monkeypatch.setattr(cm.services, "get", lambda name: house if name == "CyanHouse" else real_get(name))
    s = TvService(cm)                       # not running: the service is off
    s.toggle()
    assert house.sent == [("tv", "power")]
    s, tv = service(cm, monkeypatch, raw=None)      # running, but the TV did not let it in
    s.toggle()
    assert tv.keys == [] and house.sent[-1] == ("tv", "power")


def test_its_inputs_are_asked_once_and_switched_to(cm, monkeypatch):
    s, tv = service(cm, monkeypatch, raw={"statetype": "sourceswitch", "sourcename": "HDMI1"})
    s.tick()
    s.tick()
    assert tv.asked == 1
    assert s.state()["sources"] == [{"id": "4", "name": "PC"}, {"id": "1", "name": "TV"}]
    s.source("HDMI1")                       # the TV's own id, not pyvidaa's old "3"
    assert tv.published[1] == {"sourceid": "HDMI1"} and "changesource" in tv.published[0]


def test_picture_mode_walks_the_menu_and_is_remembered(cm, monkeypatch, tmp_path):
    s, tv = service(cm, monkeypatch, raw={"statetype": "sourceswitch", "sourcename": "HDMI1"})
    monkeypatch.setattr(type(s), "dir", property(lambda self: tmp_path))
    monkeypatch.setattr("cyanmanager.services.tv.service.KEY_GAP", 0)
    monkeypatch.setattr(s, "setting", lambda k: 2 if k == "Picture steps" else None)
    assert s.picture_mode == "Standard"
    s.set_picture("standard")
    assert tv.keys == []                    # already in it: nothing pressed
    s.toggle_picture()
    menu = ["KEY_MENU", "KEY_RIGHT", "KEY_RIGHT", "KEY_RIGHT"]
    assert tv.keys == menu + ["KEY_DOWN", "KEY_OK", "KEY_DOWN", "KEY_OK", "KEY_RETURNS", "KEY_RETURNS"]
    assert s.picture_mode == "Filmmaker" and s.state()["picture"] == "Filmmaker"
    tv.keys.clear()
    s.toggle_picture()
    assert tv.keys == menu + ["KEY_UP", "KEY_OK", "KEY_UP", "KEY_OK", "KEY_RETURNS", "KEY_RETURNS"] and s.picture_mode == "Standard"
