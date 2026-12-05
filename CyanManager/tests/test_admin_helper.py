"""The admin helper (platform/common/admin.py): a real second process over the pipe, started
here without elevation (the OS's prompt is the platform's spawn, not tested here)."""
import subprocess
import sys

import pytest

from cyanmanager.core.models import LaunchSpec
from cyanmanager.platform.common.admin import AdminHelper, AdminLauncher, Forwarded

HELPER = '''
def helper_main(address, key):
    from cyanmanager.platform.common.admin import serve
    launched = []
    def boom():
        raise ValueError("it broke")
    serve(address, key, {"add": lambda a, b: a + b, "launched": lambda: launched, "boom": boom},
          launched.append)
'''

ALLOWED = LaunchSpec(command=["/usr/bin/tool", "--x"], elevated=True)


@pytest.fixture
def helper(tmp_path):
    (tmp_path / "echo_helper.py").write_text(HELPER)
    procs = []

    def spawn(args):        # as the platforms do, but unelevated and with the test's module folder
        assert args[0] == "-c"
        p = subprocess.Popen([sys.executable, "-c", args[1], str(tmp_path), *args[3:]])
        procs.append(p)
        return lambda: None if p.poll() is None else f"ended ({p.returncode})"
    h = AdminHelper("echo_helper", spawn)
    h.WAIT = 20
    h.procs = procs
    yield h
    h.stop()
    for p in procs:
        p.wait(10)


def test_calls_go_to_the_helper_and_back(helper):
    helper.start()
    assert helper.running
    assert helper.call("add", 2, b=3) == 5
    with pytest.raises(RuntimeError, match="it broke"):
        helper.call("boom")
    with pytest.raises(RuntimeError, match="does not do"):
        helper.call("rm_rf")


def test_any_program_starts_through_the_one_helper(helper):
    helper.start()
    later = LaunchSpec(command=["/usr/bin/later"], elevated=True)
    AdminLauncher(None, helper).launch(ALLOWED)
    AdminLauncher(None, helper).launch(later)       # marked after the start: no new helper, no prompt
    assert len(helper.procs) == 1
    assert helper.call("launched") == [ALLOWED, later]


def test_stopped_it_ends_and_calls_fail(helper):
    helper.start()
    helper.stop()
    with pytest.raises(RuntimeError, match="not running"):
        helper.call("add", 1, 1)


def test_a_refused_prompt_is_an_error_and_not_asked_again():
    asked = []

    def spawn(args):
        asked.append(args)
        return lambda: "the password prompt was dismissed"
    h = AdminHelper("nothing", spawn)
    with pytest.raises(RuntimeError, match="dismissed"):
        h.start()
    assert not h.running
    with pytest.raises(RuntimeError, match="dismissed"):
        AdminLauncher(None, h).launch(ALLOWED)
    assert len(asked) == 1


class Recorder:
    def __init__(self):
        self.calls = []

    def call(self, name, *args, **kwargs):
        self.calls.append((name, args, kwargs))
        return "from helper"


class Local:
    def move(self, x):
        return "local move"

    def snapshot(self):
        return "local snapshot"

    def launch(self, spec):
        self.launched = spec


def test_forwarded_sends_only_its_methods():
    rec = Recorder()
    f = Forwarded(Local(), rec, {"move"})
    assert f.move(3) == "from helper" and rec.calls == [("move", (3,), {})]
    assert f.snapshot() == "local snapshot"


def test_admin_launcher_sends_only_elevated_programs():
    rec, local = Recorder(), Local()
    launcher = AdminLauncher(local, rec)
    plain = LaunchSpec(command=["ls"])
    launcher.launch(plain)
    launcher.launch(ALLOWED)
    assert local.launched == plain and rec.calls == [("launch", (ALLOWED,), {})]
