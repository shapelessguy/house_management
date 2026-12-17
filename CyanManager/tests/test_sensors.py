import requests

from cyanmanager.services.sensors import SensorsService


class Answer:
    def __init__(self, data):
        self.data = data

    def raise_for_status(self):
        pass

    def json(self):
        return self.data


def test_it_keeps_the_last_answer_and_forgets_it_on_failure(cm, monkeypatch):
    s = SensorsService(cm)
    monkeypatch.setattr(s, "env", lambda k, d="": {"CYANHOUSE_URL": "http://h/"}.get(k, "x"))
    data = {"desk": {"air": {"co2": 640, "stale": False}}}
    monkeypatch.setattr(requests, "get", lambda url, **kw: Answer(data) if url == "http://h/api/controls/sensors" else None)
    s.tick()
    assert s.data == data
    def down(*a, **kw):
        raise requests.ConnectionError("down")
    monkeypatch.setattr(requests, "get", down)
    s.tick()
    assert s.data is None and "down" in s.why
