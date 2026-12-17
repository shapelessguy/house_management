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


# ---------------------------------------------------------------- the registry

class MemoryRegistry:
    def __init__(self, commands=(), refuse=False):
        self.commands, self.refuse, self.writes = list(commands), refuse, 0

    def read(self):
        return list(self.commands)

    def write(self, commands):
        if self.refuse:
            raise RuntimeError("not registered to run as administrator: the password prompt was dismissed")
        self.writes += 1
        self.commands = list(commands)


class Resolver(Local):
    """resolve(): the command as it is; start(): noted."""
    def __init__(self):
        self.started = []

    def resolve(self, spec):
        if spec.empty:
            raise RuntimeError("nothing to start")
        return {"argv": list(spec.command) + list(spec.args), "cwd": spec.cwd, "files": {}}

    def start(self, run):
        self.started.append(run)


def test_a_new_program_is_registered_once():
    reg = MemoryRegistry()
    launcher = AdminLauncher(Resolver(), Recorder(), reg)
    assert launcher.register("Tool", ALLOWED) is True
    assert reg.commands == [{"app": "Tool", "run": {"argv": ["/usr/bin/tool", "--x"], "cwd": "", "files": {}}}]
    assert launcher.register("Tool", ALLOWED) is False          # saved again unchanged: no password
    assert launcher.register("Plain", LaunchSpec(command=["ls"]), keep=[ALLOWED]) is False     # not as administrator
    assert reg.writes == 1


def test_a_changed_program_drops_what_nothing_uses_any_more():
    reg = MemoryRegistry()
    launcher = AdminLauncher(Resolver(), Recorder(), reg)
    other = LaunchSpec(command=["/usr/bin/other"], elevated=True)
    launcher.register("Other", other)
    launcher.register("Tool", ALLOWED, keep=[other])
    changed = LaunchSpec(command=["/usr/bin/tool", "--y"], elevated=True)
    assert launcher.register("Tool", changed, keep=[other]) is True
    assert [c["run"]["argv"] for c in reg.commands] == [["/usr/bin/other"], ["/usr/bin/tool", "--y"]]


def test_a_refused_registration_raises():
    launcher = AdminLauncher(Resolver(), Recorder(), MemoryRegistry(refuse=True))
    with pytest.raises(RuntimeError, match="dismissed"):
        launcher.register("Tool", ALLOWED)


def test_the_helper_runs_only_what_is_registered():
    from cyanmanager.platform.common.admin import guarded
    local, reg = Resolver(), MemoryRegistry()
    launch = guarded(local, reg)
    with pytest.raises(RuntimeError, match="not registered"):
        launch(ALLOWED)
    AdminLauncher(local, Recorder(), reg).register("Tool", ALLOWED)
    launch(ALLOWED)
    launch(LaunchSpec(command=["/usr/bin/tool", "--x"]))       # asked as not elevated: still checked, as root
    with pytest.raises(RuntimeError, match="not registered"):
        launch(LaunchSpec(command=["/usr/bin/sh", "-c", "anything"]))
    assert len(local.started) == 2


def test_a_file_the_user_can_change_is_registered_by_its_content(tmp_path):
    from cyanmanager.platform.common.admin import fingerprints, guarded
    script = tmp_path / "job.sh"
    script.write_text("echo one\n")

    class Files(Resolver):
        def resolve(self, spec):
            return {**super().resolve(spec), "files": fingerprints(spec.command, lambda p: False)}
    local, reg = Files(), MemoryRegistry()
    spec = LaunchSpec(command=["/bin/sh", str(script)], elevated=True)
    AdminLauncher(local, Recorder(), reg).register("Job", spec)
    guarded(local, reg)(spec)
    script.write_text("echo two\n")
    with pytest.raises(RuntimeError, match="changed since it was registered"):
        guarded(local, reg)(spec)
    assert fingerprints([str(script)], lambda p: True) == {}     # only root can change it: not hashed


def test_saving_asks_first_and_a_refusal_saves_nothing(cm):
    from cyanmanager.core.models import AppDefinition
    asked = []

    def register(name, spec, keep):
        asked.append((name, spec, list(keep)))
        if spec is not None and spec.command == ["/usr/bin/refused"]:
            raise RuntimeError("the password prompt was dismissed")
        return True
    cm.platform.launcher.register = register
    key = cm.platform.key
    cm.save_app(AppDefinition("Tool", launch={key: ALLOWED}))
    cm.save_app(AppDefinition("Plain", launch={key: LaunchSpec(command=["ls"])}))
    assert [a[0] for a in asked] == ["Tool", "Plain"]
    with pytest.raises(RuntimeError, match="dismissed"):
        cm.save_app(AppDefinition("Bad", launch={key: LaunchSpec(command=["/usr/bin/refused"], elevated=True)}))
    assert cm.store.get_app("Bad") is None
    assert asked[-1][2] == [ALLOWED]            # the others' registrations are kept
    assert cm.delete_app("Tool") and asked[-1][:2] == ("Tool", None)
    assert cm.delete_app("Nothing") is False


def test_unticked_changed_or_removed_it_is_unregistered_at_once():
    reg = MemoryRegistry()
    launcher = AdminLauncher(Resolver(), Recorder(), reg)
    other = LaunchSpec(command=["/usr/bin/other"], elevated=True)
    launcher.register("Other", other)
    launcher.register("Tool", ALLOWED, keep=[other])
    assert launcher.register("Tool", LaunchSpec(command=["/usr/bin/tool", "--x"]), keep=[other]) is True    # unticked
    assert [c["app"] for c in reg.commands] == ["Other"]
    assert launcher.register("Tool", LaunchSpec(command=["/usr/bin/tool"]), keep=[other]) is False         # nothing to remove
    assert launcher.register("Other", None) is True and reg.commands == []                                 # removed
    assert launcher.register("Other", None) is False and reg.writes == 4


# ---------------------------------------------------------------- without the helper

class Off(Recorder):
    """A helper that is not running (not started: this PC's choice, the prompt refused)."""
    running, error = False, ""


def test_without_the_helper_forwarded_methods_run_locally():
    off = Off()
    f = Forwarded(Local(), off, {"move"})
    assert f.move(3) == "local move" and off.calls == []
    off.running = True                  # started later (the tray): through it again
    assert f.move(3) == "from helper"


def test_without_the_helper_nothing_runs_as_administrator():
    off, local = Off(), Local()
    launcher = AdminLauncher(local, off)
    with pytest.raises(RuntimeError, match="without administrator rights"):
        launcher.launch(ALLOWED)
    plain = LaunchSpec(command=["ls"])
    launcher.launch(plain)
    assert local.launched == plain and off.calls == []


class Switchable:
    def __init__(self, refuse=False):
        self.running, self.error, self.refuse, self.starts = False, "", refuse, 0

    def start(self):
        self.starts += 1
        if self.refuse:
            self.error = "the prompt was refused"
            raise RuntimeError(self.error)
        self.running = True

    def stop(self):
        self.running, self.error = False, "stopped"


def test_admin_at_start_is_remembered_on_this_pc(cm):
    from dataclasses import replace
    helper = Switchable()
    cm.platform = replace(cm.platform, admin=helper)
    assert cm.admin_at_start and cm.admin_state() == {"running": False, "at_start": True, "error": ""}
    cm.set_admin(False)
    assert not cm.admin_at_start and (cm.platform.config_dir / "local.json").exists()
    cm.start_admin(at_start=True)               # as CyanManager starts: not asked
    assert helper.starts == 0 and not cm.admin_state()["running"]
    cm.set_admin(True)
    assert helper.running and cm.admin_at_start and cm.admin_state()["running"]
    cm.set_admin(False)
    assert not helper.running and not cm.admin_at_start


def test_a_refused_prompt_leaves_the_choice_as_it_was(cm):
    from dataclasses import replace
    cm.platform = replace(cm.platform, admin=Switchable(refuse=True))
    cm.set_admin(False)
    with pytest.raises(RuntimeError, match="refused"):
        cm.set_admin(True)
    assert not cm.admin_at_start
