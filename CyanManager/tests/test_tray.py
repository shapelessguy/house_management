"""Starting at login (the KDE backend's desktop entry, Windows' Run key) and the tray's server thread."""
import socket
import sys
import urllib.request

import pytest

from cyanmanager.tray import ServerThread


def _kde():
    pytest.importorskip("dbus_next")         # the KDE backend loads only on Linux
    from cyanmanager.platform.linux_kde import autostart
    return autostart


def test_autostart_entry_written_and_removed(tmp_path):
    XdgAutostart = _kde().XdgAutostart
    a = XdgAutostart(tmp_path / "autostart" / "cyanmanager.desktop")
    assert not a.enabled()
    a.set(True)
    assert a.enabled()
    text = a.path.read_text()
    assert "[Desktop Entry]" in text and "-m cyanmanager tray" in text
    a.set(False)
    assert not a.enabled()
    a.set(False)                # already off: nothing to do


def test_exec_arguments_quoted():
    _quoted = _kde()._quoted
    assert _quoted("/usr/bin/python") == "/usr/bin/python"
    assert _quoted("/home/me/my apps/python") == '"/home/me/my apps/python"'
    assert _quoted('a"b$c') == '"a\\"b\\$c"'


@pytest.mark.skipif(sys.platform != "win32", reason="Windows' Run key")
def test_run_key_command_starts_the_tray_without_a_console():
    from cyanmanager.platform.windows.autostart import RunKeyAutostart
    cmd = RunKeyAutostart().command()        # what set(True) would write; the registry is not touched
    assert cmd.endswith("-m cyanmanager tray") and "pythonw.exe" in cmd.lower()


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_server_thread_starts_answers_and_stops(cm):
    port = _free_port()
    server = ServerThread(cm, "127.0.0.1", port)
    server.start(timeout=20)
    with urllib.request.urlopen(server.url + "api/services", timeout=5) as r:
        assert r.status == 200
    server.stop()
    assert not server.thread.is_alive()


def test_server_thread_port_taken_is_an_error(cm):
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        server = ServerThread(cm, "127.0.0.1", busy.getsockname()[1])
        with pytest.raises(RuntimeError, match="already running"):
            server.start(timeout=20)


def test_restart_starts_the_same_command_again():
    from cyanmanager.tray import restart_command
    assert restart_command([r"C:\x\cyanmanager\__main__.py", "tray"], r"C:\venv\python.exe") == \
        [r"C:\venv\python.exe", "-m", "cyanmanager", "tray"]
    assert restart_command(["/x/cyanmanager/__main__.py", "tray", "--port", "9000"], "/venv/python") == \
        ["/venv/python", "-m", "cyanmanager", "tray", "--port", "9000"]


def test_restart_on_linux_starts_it_in_a_unit_of_its_own():
    from cyanmanager.tray import own_unit
    cmd = ["/venv/python", "-m", "cyanmanager", "tray"]
    assert own_unit(cmd, "/repo", None) == cmd           # no systemd: as it is
    assert own_unit(cmd, "/repo", "/usr/bin/systemd-run", now=1234.5) == \
        ["/usr/bin/systemd-run", "--user", "--collect", "--quiet", "--unit=cyanmanager-tray-1234",
         "-p", "WorkingDirectory=/repo", "-p", "After=cyanmanager-openrgb.service", *cmd]


def test_a_taken_port_is_seen():
    import socket
    from cyanmanager.tray import port_taken
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        port = s.getsockname()[1]
        assert port_taken("127.0.0.1", port)
    assert not port_taken("127.0.0.1", port)
