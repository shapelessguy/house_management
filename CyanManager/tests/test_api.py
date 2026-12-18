from fastapi.testclient import TestClient

from cyanmanager.api.server import create_app


def test_api_flow(cm):
    c = TestClient(create_app(cm))
    assert c.get("/api/state").json()["platform"] == "fake"
    assert len(c.get("/api/scan").json()["unmatched_windows"]) == 3
    assert "Konsole" in c.post("/api/applications/from_window", json={"window_id": "w2"}).json()
    body = c.get("/api/applications").json()["Konsole"]
    body["startup"] = {"linux": True}
    assert c.put("/api/applications/Konsole?rename_to=Terminal", json=body).status_code == 200
    apps = c.get("/api/applications").json()
    assert list(apps) == ["Terminal"] and apps["Terminal"]["startup"] == {"linux": True}
    assert c.post("/api/applications/from_window", json={"window_id": "nope"}).status_code == 400
    assert c.delete("/api/applications/Terminal").status_code == 200
    assert c.delete("/api/applications/Terminal").status_code == 404


def test_move_and_set_window(cm):
    c = TestClient(create_app(cm))
    assert c.get("/").status_code == 200
    r = c.post("/api/windows/move", json={"window_id": "w1", "display_id": "acme-a24-2", "mode": "left"})
    assert r.status_code == 200, r.text
    w1 = next(w for w in c.get("/api/scan").json()["unmatched_windows"] if w["id"] == "w1")
    assert w1["display_id"] == "acme-a24-2" and w1["rect"] == {"x": 1920, "y": 0, "width": 960, "height": 1080}
    assert c.post("/api/windows/set", json={"window_id": "w1", "state": "minimized"}).status_code == 200
    assert c.post("/api/windows/move", json={"window_id": "w1", "display_id": "acme-a24-2", "mode": "x"}).status_code == 400


def test_virtual_desktops(cm):
    c = TestClient(create_app(cm))
    s = c.get("/api/scan").json()
    assert [d["number"] for d in s["desktops"]] == [1, 2] and s["current_desktop"] == "vd-a"
    assert c.post("/api/windows/desktop", json={"window_id": "w1", "numbers": [2]}).status_code == 200
    assert c.post("/api/windows/desktop", json={"window_id": "w3", "numbers": [1, 2]}).status_code == 200
    assert c.post("/api/windows/desktop", json={"window_id": "w2", "numbers": []}).status_code == 200
    wins = {w["id"]: w for w in c.get("/api/scan").json()["unmatched_windows"]}
    assert wins["w1"]["desktop_ids"] == ["vd-b"] and wins["w2"]["desktop_ids"] == []
    assert wins["w3"]["desktop_ids"] == ["vd-a", "vd-b"]
    assert c.post("/api/windows/desktop", json={"window_id": "w1", "numbers": [5]}).status_code == 400
    assert c.post("/api/desktops/create").json() == {"number": 3}
    assert c.post("/api/desktops/switch", json={"number": 3}).status_code == 200
    assert c.get("/api/scan").json()["current_desktop"] == "vd-3"


def test_close_window(cm):
    from fastapi.testclient import TestClient
    from cyanmanager.api.server import create_app
    c = TestClient(create_app(cm))
    assert c.post("/api/windows/close", json={"window_id": "w2"}).status_code == 200
    assert all(w.id != "w2" for w in cm.platform.desktop.windows())
    assert c.post("/api/windows/close", json={"window_id": "w2"}).status_code == 400


def test_layouts_per_monitor_profile(cm):
    c = TestClient(create_app(cm))
    cm.app_from_window("w2")
    c.put("/api/devices/monitor-profiles/Work")
    l = c.get("/api/layout").json()
    assert (l["layout"], l["active"], l["layouts"], l["monitor_profiles"]) == (None, None, [], ["Work"])
    assert c.post("/api/layouts/Work").json() == {"layout": "Work"}
    assert c.post("/api/layouts/Work").status_code == 400
    body = {"display_id": "acme-a24-1", "rect": {"x": 1, "y": 2, "width": 300, "height": 200}}
    assert c.put("/api/applications/Konsole/placement?layout=Work", json=body).status_code == 200
    work = c.get("/api/layout?layout=Work").json()
    default = c.get("/api/layout?layout=default").json()
    assert work["layout"] == "Work" and work["apps"][0]["placement"]["display_id"] == "acme-a24-1"
    assert default["apps"][0]["placement"]["display_id"] == "acme-a24-2"
    assert c.post("/api/layout/apply", json={"layout": "Work"}).json()["moved"] == ["Konsole"]
    assert c.get("/api/layout?layout=Gaming").status_code == 404
    assert c.delete("/api/layouts/default").status_code == 400
    assert c.delete("/api/layouts/Work").json() == {"ok": True}
