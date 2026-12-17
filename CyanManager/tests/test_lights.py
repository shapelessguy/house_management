from cyanmanager.services.lights.service import OFF, ON, LightsService


def test_mousepad_state_follows_what_was_set(cm, monkeypatch):
    lights = LightsService(cm, None)
    assert lights.state() is None                              # not known before anything set or read
    monkeypatch.setattr(LightsService, "_set", staticmethod(lambda kind, color: True))
    lights.set_color("mousepad", ON)
    assert lights.state() == "on"
    lights.set_color("Mousepad", OFF)
    assert lights.state() == "off"


def test_mousepad_state_read_back_from_openrgb(cm, monkeypatch):
    lights = LightsService(cm, None)
    monkeypatch.setattr(LightsService, "_get", staticmethod(lambda kind: OFF))
    lights._read_mousepad()
    assert lights.state() == "off"


def test_mousepad_is_in_cyanhouses_info(cm):
    assert "mousepad" in cm.services.get("API Server").info()
