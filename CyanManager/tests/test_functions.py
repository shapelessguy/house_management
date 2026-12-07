from fastapi.testclient import TestClient

from cyanmanager.api.server import create_app
from cyanmanager.core.models import FunctionDefinition, LaunchSpec


def test_functions_api_and_hotkey_action(cm):
    c = TestClient(create_app(cm))
    key = cm.platform.key
    body = {"description": "boot", "run": {key: {"command": ["/bin/true", "a b"]},
                                            "other": {"command": ["x"], "elevated": True}}}
    assert c.put("/api/functions/Boot", json=body).status_code == 200
    got = c.get("/api/functions").json()["Boot"]
    assert got["run"][key]["command"] == ["/bin/true", "a b"] and got["run"]["other"]["elevated"]

    assert c.post("/api/functions/Boot/run").status_code == 200
    assert cm.platform.launcher.launched[-1].command == ["/bin/true", "a b"]

    cm.services.run_action("RUN_FUNCTION", {"function": "Boot"})     # what a hotkey does
    assert len(cm.platform.launcher.launched) == 2

    assert c.put("/api/functions/Boot?rename_to=Reboot", json=body).status_code == 200
    assert set(c.get("/api/functions").json()) == {"Reboot"}
    assert c.post("/api/functions/Boot/run").status_code == 400
    assert c.delete("/api/functions/Reboot").status_code == 200
    assert c.delete("/api/functions/Reboot").status_code == 404
    assert c.get("/api/applications").status_code == 200          # applications untouched


def test_a_function_without_a_command_here_says_so(cm):
    cm.save_function(FunctionDefinition("Win only", run={"elsewhere": LaunchSpec(command=["x"])}))
    try:
        cm.run_function("Win only")
    except Exception as e:
        assert "no command" in str(e)
    else:
        raise AssertionError("ran nothing without saying so")


def test_admin_registry_keeps_functions_and_apps(cm, monkeypatch):
    calls = []
    monkeypatch.setattr(cm.platform.launcher, "register", lambda name, spec, keep: calls.append((name, spec, list(keep))),
                        raising=False)
    key = cm.platform.key
    root = LaunchSpec(command=["/usr/bin/efibootmgr"], elevated=True)
    cm.save_function(FunctionDefinition("Boot", run={key: root}))
    assert calls[-1][1] == root and calls[-1][2] == []
    # saving something else keeps the function's admin command registered
    cm.save_function(FunctionDefinition("Plain", run={key: LaunchSpec(command=["ls"])}))
    assert calls[-1][2] == [root]
    cm.delete_function("Boot")
    assert calls[-1][1] is None and calls[-1][2] == []
