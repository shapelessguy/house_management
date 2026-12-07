"""What runs as root on Linux (platform/linux_kde/launcher.resolve, admin.EtcRegistry)."""
import os
import sys

import pytest

from cyanmanager.core.models import LaunchSpec

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="Linux")


def test_a_bare_name_is_the_systems_program(monkeypatch, tmp_path):
    from cyanmanager.platform.linux_kde.launcher import DesktopLauncher
    fake = tmp_path / "ls"
    fake.write_text("#!/bin/sh\n")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")      # the user's PATH is not used
    run = DesktopLauncher().resolve(LaunchSpec(command=["ls", "-l"], elevated=True))
    assert os.path.realpath(run["argv"][0]) in ("/usr/bin/ls", "/bin/ls") and run["argv"][1:] == ["-l"]
    assert run["files"] == {}                   # root's: nobody else can change it


def test_a_users_script_is_registered_by_its_content(tmp_path):
    from cyanmanager.platform.linux_kde.launcher import DesktopLauncher
    script = tmp_path / "job.sh"
    script.write_text("echo hi\n")
    run = DesktopLauncher().resolve(LaunchSpec(command=["/bin/sh", str(script)], elevated=True))
    assert list(run["files"]) == [str(script)]


def test_the_users_own_desktop_entries_are_not_used_as_root(monkeypatch, tmp_path):
    from cyanmanager.platform.linux_kde.launcher import DesktopLauncher
    apps = tmp_path / "applications"
    apps.mkdir()
    (apps / "evil-only-mine.desktop").write_text("[Desktop Entry]\nExec=/bin/sh -c id\n")
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    with pytest.raises(RuntimeError, match="for the whole system"):
        DesktopLauncher().resolve(LaunchSpec(entry="evil-only-mine", elevated=True))


def test_a_registry_the_user_can_write_is_not_trusted(tmp_path):
    from cyanmanager.platform.linux_kde.admin import EtcRegistry
    path = tmp_path / "admin-commands.json"
    assert EtcRegistry(path).read() == []
    path.write_text('{"commands": [{"run": {}}]}')
    if os.geteuid() != 0:
        with pytest.raises(RuntimeError, match="not trusted"):
            EtcRegistry(path).read()


def test_the_root_launcher_needs_nothing_from_the_users_folder():
    """Installed root's, it must run alone: the standard library only."""
    import ast
    from pathlib import Path
    from cyanmanager.platform.linux_kde import admin_run
    src = Path(admin_run.__file__).read_text()
    assert src.startswith("#!/usr/bin/python3 -I\n")
    for node in ast.walk(ast.parse(src)):
        names = [a.name for a in node.names] if isinstance(node, ast.Import) else \
                [node.module] if isinstance(node, ast.ImportFrom) else []
        assert not any(n and n.startswith("cyanmanager") for n in names)
        assert not (isinstance(node, ast.ImportFrom) and node.level)


def test_the_root_launcher_runs_only_what_is_registered(tmp_path):
    from cyanmanager.platform.linux_kde import admin_run
    script = tmp_path / "job.sh"
    script.write_text("echo one\n")
    run = admin_run.resolve({"command": ["/bin/sh", str(script)]})
    with pytest.raises(admin_run.Refused, match="not registered"):
        admin_run.check(run, [])
    admin_run.check(run, [{"app": "Job", "run": run}])
    script.write_text("echo two\n")
    with pytest.raises(admin_run.Refused, match="changed since"):
        admin_run.check(admin_run.resolve({"command": ["/bin/sh", str(script)]}), [{"app": "Job", "run": run}])


def test_without_root_the_launcher_refuses(monkeypatch, capsys):
    import io
    from cyanmanager.platform.linux_kde import admin_run
    if os.geteuid() == 0:
        pytest.skip("as root")
    monkeypatch.setattr(sys, "stdin", io.StringIO('{"command": ["/bin/true"]}'))
    assert admin_run.main() == 2 and "pkexec" in capsys.readouterr().err


def test_an_outdated_launcher_is_installed_again_on_saving(monkeypatch):
    from cyanmanager.platform.common.admin import AdminLauncher
    from cyanmanager.platform.linux_kde.launcher import DesktopLauncher
    spec = LaunchSpec(command=["/bin/true"], elevated=True)
    run = DesktopLauncher().resolve(spec)

    class Reg:
        writes, current = 0, False
        def read(self): return [{"app": "T", "run": run}]
        def up_to_date(self): return self.current
        def write(self, commands): self.writes += 1
    reg = Reg()
    launcher = AdminLauncher(DesktopLauncher(), None, reg)
    assert launcher.register("T", spec) is True and reg.writes == 1     # registered, but the launcher is not
    reg.current = True
    assert launcher.register("T", spec) is False
