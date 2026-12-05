from cyanmanager.core.matching import assign_windows, program_pids, programs
from cyanmanager.core.models import AppDefinition, LaunchSpec, Matcher, ProcessInfo, Rect, WindowInfo
from cyanmanager.core.program import program_of, runs
from cyanmanager.platform.common.rules import PosixRules, WindowsRules

LINUX, WIN = PosixRules(), WindowsRules()
exec_command = LINUX.entry_command


def P(pid, name, exe="", *cmd):
    return ProcessInfo(pid, name, exe, tuple(cmd) or ((exe or name),))


def test_a_script_is_told_apart_by_its_arguments():
    prog = program_of(LaunchSpec(command=["python3", "-u", "/home/u/sync/cyanSync.py", "phone"]), LINUX)
    assert runs(prog, P(1, "python3", "/usr/bin/python3", "python3", "cyanSync.py", "phone"), LINUX)
    assert runs(prog, P(1, "python3", "/usr/bin/python3", "/usr/bin/python3", "/home/u/sync/cyanSync.py", "phone", "x"), LINUX)
    assert not runs(prog, P(1, "python3", "", "python3", "cyanSync.py", "laptop"), LINUX)
    assert not runs(prog, P(1, "python3", "", "python3", "/other/cyanSync.py", "phone"), LINUX)
    assert not runs(prog, P(1, "python3", "", "python3", "other.py"), LINUX)


def test_a_program_by_its_file_or_name():
    prog = program_of(LaunchSpec(command=["/home/u/SVP4/SVPManager", "-x"]), LINUX)
    assert runs(prog, P(1, "SVPManager", "/home/u/SVP4/SVPManager"), LINUX)
    assert not runs(prog, P(1, "svpmanager"), LINUX)          # Linux names keep their case
    win = program_of(LaunchSpec(command=["C:/Program Files/X/Foo.exe"]), WIN)
    assert runs(win, P(1, "FOO.EXE"), WIN)
    assert runs(win, P(1, "x", "c:\\program files\\x\\foo.exe"), WIN)


def test_runs_as_names_the_process():
    proxy = program_of(LaunchSpec(command=["C:/Chrome/chrome_proxy.exe", "--app-id=a"], process="chrome.exe"), WIN)
    assert runs(proxy, P(1, "chrome.exe"), WIN) and not runs(proxy, P(1, "chrome_proxy.exe"), WIN)
    entry = program_of(LaunchSpec(entry="Spotify", process="Spotify.exe"), WIN)
    assert runs(entry, P(1, "Spotify.exe"), WIN)


def test_an_installed_entry_runs_its_exec():
    assert exec_command("env GDK_BACKEND=x11 /opt/foo/foo --x %U") == ["/opt/foo/foo", "--x"]
    assert exec_command("/usr/bin/flatpak run --branch=stable --command=thunderbird net.thunderbird.Thunderbird %U") == ["thunderbird"]
    assert exec_command("/usr/bin/flatpak run org.x.Y") == []
    prog = program_of(LaunchSpec(entry="org.kde.kcalc"), LINUX, "kcalc %u")
    assert runs(prog, P(1, "kcalc", "/usr/bin/kcalc"), LINUX)


def win(wid, pid, title="t", app_id=""):
    return WindowInfo(wid, title, app_id, pid, Rect(0, 0, 10, 10))


def test_a_shared_program_is_running_only_by_its_windows(cm):
    from cyanmanager.core.models import ProcessInfo
    cm.platform.processes.process_list.append(ProcessInfo(500, "chrome", "/opt/chrome/chrome", ("/opt/chrome/chrome",)))
    cm.platform.desktop.window_list.append(win("c1", 500, "WhatsApp Web"))
    for name, kw in (("WhatsApp", "WhatsApp Web"), ("Cyan House", "Cyan House")):
        cm.store.put_app(AppDefinition(name, match={"linux": Matcher(title=kw)},
                                       launch={"linux": LaunchSpec(command=["/opt/chrome/chrome", "--app-id=" + name])}))
    st = {a.name: a for a in cm.scan().apps}
    assert st["WhatsApp"].running and [w.id for w in st["WhatsApp"].windows] == ["c1"] and st["WhatsApp"].pids == ()
    assert not st["Cyan House"].running
    assert cm.stop_app("WhatsApp", grace=0.1)["terminated"] == []     # the browser is not ended


def test_windows_follow_the_processes():
    apps = [AppDefinition("Sync", launch={"linux": LaunchSpec(command=["python3", "sync.py"])}),
            AppDefinition("Calc", match={"linux": Matcher(app_id="org.kde.kcalc")})]
    procs = [P(1, "python3", "", "python3", "sync.py"), P(2, "python3", "", "python3", "other.py")]
    progs = programs(apps, "linux", LINUX)
    pids = program_pids(progs, procs, LINUX)
    assert pids == {"Sync": {1}, "Calc": set()}
    assigned, unmatched = assign_windows(apps, "linux", [win("a", 1), win("b", 2), win("c", 3, app_id="org.kde.kcalc")], pids, progs)
    assert [w.id for w in assigned["Sync"]] == ["a"] and [w.id for w in assigned["Calc"]] == ["c"]
    assert [w.id for w in unmatched] == ["b"]


def test_saved_process_and_command_line_fields_become_the_program():
    from cyanmanager.platform.windows.legacy import upgrade_app
    a = AppDefinition.from_dict("X", upgrade_app({"match": {
        "linux": {"app_id": "", "process": "", "cmdline_contains": "llm_client.py provider"},
        "windows": {"process": "Mattermost.exe", "title_include": ["Mattermost"]}},
        "launch": {"windows": {"entry": "Mattermost"}}}))
    assert a.launch["linux"].command == ["python3", "llm_client.py", "provider"]
    assert a.launch["windows"].process == "Mattermost.exe" and a.match["windows"].title == "Mattermost"
    assert "process" not in a.to_dict()["match"]["windows"]


def test_a_wrapper_script_and_what_a_run_starts_are_the_applications():
    prog = program_of(LaunchSpec(entry="claude"), LINUX, "/usr/bin/claude-wrapper %u")
    procs = [ProcessInfo(1, "systemd"),
             ProcessInfo(10, "bash", "/usr/bin/bash", ("/usr/bin/bash", "/usr/bin/claude-wrapper"), ppid=1),
             ProcessInfo(11, "claude", "/usr/lib/claude/claude", ("/usr/lib/claude/claude",), ppid=10),
             ProcessInfo(12, "claude", "/usr/lib/claude/claude", ("/usr/lib/claude/claude", "--type=zygote"), ppid=11),
             ProcessInfo(20, "bash", "/usr/bin/bash", ("bash",), ppid=1)]
    assert program_pids({"Claude": prog}, procs, LINUX) == {"Claude": {10, 11, 12}}


def test_a_child_goes_to_its_nearest_run():
    progs = {"Konsole": program_of(LaunchSpec(command=["/usr/bin/konsole"]), LINUX),
             "Sync": program_of(LaunchSpec(command=["python3", "sync.py"]), LINUX)}
    procs = [ProcessInfo(1, "konsole", "/usr/bin/konsole"),
             ProcessInfo(2, "bash", "/usr/bin/bash", ("bash",), ppid=1),
             ProcessInfo(3, "python3", "/usr/bin/python3", ("python3", "sync.py"), ppid=2),
             ProcessInfo(4, "rsync", "/usr/bin/rsync", ("rsync",), ppid=3)]
    assert program_pids(progs, procs, LINUX) == {"Konsole": {1, 2}, "Sync": {3, 4}}


def test_an_entry_with_arguments():
    spec = LaunchSpec.from_dict({"entry": "code", "args": ["/home/u/proj"]})
    assert spec.to_dict()["args"] == ["/home/u/proj"]
    assert runs(program_of(spec, LINUX, "/usr/share/code/code %F"), P(1, "code", "/usr/share/code/code"), LINUX)


def test_an_installed_apps_windows_are_its_own_without_an_app_id():
    from cyanmanager.core.matching import window_ids
    from cyanmanager.core.models import InstalledApp
    apps = [AppDefinition("Calc", launch={"linux": LaunchSpec(entry="org.kde.kcalc")}),
            AppDefinition("Spotify", launch={"windows": LaunchSpec(entry="Spotify")})]   # a Start menu name
    inst = [InstalledApp("org.kde.kcalc", "KCalc"), InstalledApp("SpotifyAB.SpotifyMusic_x!Spotify", "Spotify")]
    ids = window_ids(apps, "linux", inst)
    assigned, _ = assign_windows(apps, "linux", [win("c", 9, app_id="org.kde.kcalc")], {}, None, ids)
    assert [w.id for w in assigned["Calc"]] == ["c"]
    assert "spotifyab.spotifymusic_x!spotify" in window_ids(apps, "windows", inst)["Spotify"]
