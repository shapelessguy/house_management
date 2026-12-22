"""The password another program hands over, and TYPE_PASSWORD that types it."""
import logging

import pytest
from fastapi.testclient import TestClient

from cyanmanager.api.server import create_app
from cyanmanager.core.hotkeys import Binding

SECRET = "p\u00e4ss W0rd"


def typed(cm):
    return [d[1] for d in cm.services.get("Desk").input.done if d[0] == "type"]


def test_it_is_set_and_cleared_but_never_given_back(cm):
    c = TestClient(create_app(cm))
    assert c.get("/api/password").json() == {"set": False}
    r = c.put("/api/password", json={"password": SECRET})
    assert r.json() == {"set": True} and SECRET not in r.text
    assert c.get("/api/password").json() == {"set": True}
    assert SECRET not in repr(cm.password) and SECRET not in c.get("/api/hotkeys").text
    assert c.put("/api/password", json={"password": "two\nlines"}).status_code == 400
    assert c.delete("/api/password").json() == {"set": False}


def test_it_is_not_saved(cm, tmp_path):
    cm.password.set(SECRET)
    cm.hotkeys.put_bindings([Binding("Ctrl+Alt+P", "TYPE_PASSWORD")])
    files = [p for p in tmp_path.rglob("*") if p.is_file()]
    assert files and not any(SECRET.encode() in p.read_bytes() for p in files)


def test_only_its_hotkey_types_it(cm):
    cm.password.set(SECRET)
    c = TestClient(create_app(cm))
    assert c.post("/api/hotkeys/run", json={"action": "TYPE_PASSWORD"}).status_code == 400
    assert "TYPE_PASSWORD" not in cm.services.actions()          # what the network API and the LLM get
    assert "TYPE_TEXT" in cm.services.actions()
    with pytest.raises(ValueError):
        cm.services.run_action("TYPE_PASSWORD")
    b = Binding("Ctrl+Alt+P", "TYPE_PASSWORD")
    cm.hotkeys._by_chord = {b.chord().slug: [b]}
    assert c.post("/api/hotkeys/press", json={"keys": "Ctrl+Alt+P"}).status_code == 400
    assert typed(cm) == []
    cm.hotkeys._do_press(b.chord().slug)                         # the key itself
    assert typed(cm) == [SECRET] and cm.hotkeys.last["error"] is None


def test_failures_say_why_without_the_password(cm, caplog):
    b = Binding("Ctrl+Alt+P", "TYPE_PASSWORD")
    cm.hotkeys._by_chord = {b.chord().slug: [b]}
    with caplog.at_level(logging.DEBUG):
        cm.hotkeys._do_press(b.chord().slug)
        assert "no password set" in cm.hotkeys.last["error"]
        cm.password.set(SECRET)

        def refuse(text):
            raise OSError(f"cannot type {text}")
        cm.services.get("Desk").input.type_text = refuse
        cm.hotkeys._do_press(b.chord().slug)
    assert "OSError" in cm.hotkeys.last["error"]
    assert SECRET not in cm.hotkeys.last["error"] and SECRET not in caplog.text
