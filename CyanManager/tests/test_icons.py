from fastapi.testclient import TestClient

from cyanmanager.api.server import create_app
from cyanmanager.core.models import AppDefinition, Matcher


def test_scan_says_where_the_program_is(cm):
    cm.store.put_app(AppDefinition("Firefox", match={"linux": Matcher(app_id="org.mozilla.firefox")}))
    cm.store.put_app(AppDefinition("Thunderbird", match={"linux": Matcher(app_id="org.mozilla.Thunderbird")}))
    st = {a.name: a for a in cm.scan().apps}
    assert st["Firefox"].exe == "/usr/lib64/firefox/firefox" and st["Firefox"].app_id == "org.mozilla.firefox"
    assert st["Firefox"].windows[0].exe == "/usr/lib64/firefox/firefox"
    # not running: its app id still comes from the profile, for its icon
    assert st["Thunderbird"].exe == "" and st["Thunderbird"].app_id == "org.mozilla.Thunderbird"


def test_a_stopped_app_is_found_by_its_start_command(cm):
    from cyanmanager.core.models import LaunchSpec
    cm.store.put_app(AppDefinition("SVP", match={"linux": Matcher(app_id="SVPManager")},
                                   launch={"linux": LaunchSpec(command=["/opt/svp/SVPManager", "-activate"])}))
    st = next(a for a in cm.scan().apps if a.name == "SVP")
    assert not st.running and st.exe == "/opt/svp/SVPManager"


def test_icon_route(cm):
    c = TestClient(create_app(cm))
    r = c.get("/api/icon", params={"app_id": "org.mozilla.firefox"})
    assert r.status_code == 200 and r.headers["content-type"].startswith("image/svg+xml")
    assert c.get("/api/icon", params={"exe": "/usr/bin/python3"}).status_code == 200
    assert c.get("/api/icon", params={"app_id": "nothing"}).status_code == 404
    assert c.get("/api/icon").status_code == 404
