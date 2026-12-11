import subprocess
import sys
import time

import pytest
from fastapi.testclient import TestClient

from cyanmanager.api.server import create_app
from cyanmanager.core.models import FunctionDefinition, LaunchSpec, TriggerSpec


def wait_for(cond, timeout=10.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.05)
    return False


@pytest.fixture
def real_launch(cm, monkeypatch):
    """The fake launcher, but commands really run (and can be waited for)."""
    launcher = cm.platform.launcher

    def launch(spec):
        launcher.launched.append(spec)
        return subprocess.Popen(spec.command)
    monkeypatch.setattr(launcher, "launch", launch)
    return launcher


@pytest.fixture
def triggers(cm):
    yield cm.triggers
    cm.triggers.stop()


def test_trigger_is_per_os_and_saved_only_when_set():
    fn = FunctionDefinition.from_dict("F", {"run": {}, "trigger": {"a": {"script": "/x.py", "interval": 2}, "b": {"script": ""}}})
    assert fn.trigger_on("a") == TriggerSpec("/x.py", 2.0)
    assert fn.trigger_on("b") is None and fn.trigger_on("c") is None
    assert fn.to_dict()["trigger"] == {"a": {"script": "/x.py", "interval": 2.0}}
    assert "trigger" not in FunctionDefinition("G").to_dict()
    with pytest.raises(ValueError):
        TriggerSpec.from_dict({"script": "/x.py", "interval": 0})


def test_check_fires_the_command_and_polling_waits_for_it(cm, tmp_path, real_launch, triggers):
    marks, ran = tmp_path / "checks", tmp_path / "ran"
    script = tmp_path / "trig.py"
    # true on the 2nd check only; each check leaves a mark
    script.write_text(f"""
from pathlib import Path
M = Path({str(marks)!r})
def check():
    with M.open("a") as f: f.write("c")
    print("checked", len(M.read_text()))
    return len(M.read_text()) == 2
""")
    # the command takes a while: no check may happen while it runs
    cmd = [sys.executable, "-c",
           f"import time, pathlib; n = len(pathlib.Path({str(marks)!r}).read_text()); time.sleep(0.6); "
           f"pathlib.Path({str(ran)!r}).write_text(str(n) + ' ' + str(len(pathlib.Path({str(marks)!r}).read_text())))"]
    key = cm.platform.key
    cm.save_function(FunctionDefinition("F", run={key: LaunchSpec(command=cmd)},
                                        trigger={key: TriggerSpec(str(script), 0.1)}))
    triggers.start()
    assert wait_for(lambda: ran.exists())
    assert ran.read_text() == "2 2"                                  # no check while it ran
    assert wait_for(lambda: len(marks.read_text()) >= 4)             # and polling went on after it
    st = triggers.describe()["F"]
    assert st["fired"] == 1 and st["state"] in ("polling", "running") and not st["error"]
    assert "checked 1" in triggers.log("F")                          # what the script prints is kept

    c = TestClient(create_app(cm))
    assert c.get("/api/triggers").json()["F"]["fired"] == 1
    assert "checked" in c.get("/api/triggers/F/log").text

    # the trigger taken away: its runner stops
    cm.save_function(FunctionDefinition("F", run={key: LaunchSpec(command=cmd)}))
    assert wait_for(lambda: "F" not in triggers.describe())
    n = len(marks.read_text())
    time.sleep(0.4)
    assert len(marks.read_text()) == n


def test_a_script_without_check_says_so(cm, tmp_path, triggers):
    script = tmp_path / "bad.py"
    script.write_text("def execute():\n    pass\n")
    key = cm.platform.key
    cm.save_function(FunctionDefinition("F", run={key: LaunchSpec(command=["true"])},
                                        trigger={key: TriggerSpec(str(script), 1)}))
    triggers.start()
    assert wait_for(lambda: triggers.describe()["F"]["state"] == "retrying")
    assert "no check()" in triggers.describe()["F"]["error"]


def test_a_check_that_raises_keeps_polling(cm, tmp_path, triggers):
    script = tmp_path / "boom.py"
    script.write_text("def check():\n    raise ValueError('nope')\n")
    key = cm.platform.key
    cm.save_function(FunctionDefinition("F", trigger={key: TriggerSpec(str(script), 0.1)}))
    triggers.start()
    assert wait_for(lambda: "nope" in triggers.describe()["F"]["error"])
    assert triggers.describe()["F"]["state"] == "polling"


def test_only_the_current_profile_and_os(cm, tmp_path, triggers):
    script = tmp_path / "t.py"
    script.write_text("def check():\n    return False\n")
    key = cm.platform.key
    cm.save_function(FunctionDefinition("Here", trigger={key: TriggerSpec(str(script), 1)}))
    cm.save_function(FunctionDefinition("Elsewhere", trigger={"other-os": TriggerSpec(str(script), 1)}))
    triggers.start()
    assert set(triggers.describe()) == {"Here"}
    cm.store.switch("another")
    assert wait_for(lambda: triggers.describe() == {})
