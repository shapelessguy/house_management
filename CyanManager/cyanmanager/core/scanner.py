"""Scanning: what is running now, against the profile's applications."""
from __future__ import annotations

from dataclasses import replace

from .displays import place_windows, unique_ids
from .matching import assign_windows, program_pids, programs, window_ids
from .program import is_interpreter, program_of, runs
from .models import (AppDefinition, AppStatus, InstalledApp, LaunchSpec, Matcher, ProcessInfo,
                     ScanResult, Snapshot, WindowInfo)
from .ports import Platform, ProgramRules


def take_snapshot(platform: Platform) -> Snapshot:
    state = platform.desktop.snapshot()
    displays = unique_ids(list(state.displays))
    windows = place_windows(list(state.windows), displays)
    processes = tuple(platform.processes.list_processes())
    by_pid = {p.pid: p for p in processes}
    windows = tuple(replace(w, process_name=by_pid[w.pid].name, exe=by_pid[w.pid].exe) if w.pid in by_pid else w
                    for w in windows)
    return Snapshot(displays=tuple(displays), windows=windows, processes=processes,
                    desktops=tuple(sorted(state.desktops, key=lambda d: d.number)),
                    current_desktop=state.current_desktop)


def scan(platform: Platform, apps: list[AppDefinition], snapshot: Snapshot | None = None,
         installed: list[InstalledApp] | None = None) -> ScanResult:
    """Each application's processes (the runs of its program) and windows.
    `installed`: the OS's entries, whose Exec says what an entry runs."""
    snap = snapshot or take_snapshot(platform)
    key = platform.key
    by_pid = {p.pid: p for p in snap.processes}
    installed = list(installed or ())
    progs = programs(apps, key, platform.rules, {**{i.name.casefold(): i.command for i in installed},
                                 **{i.id.casefold(): i.command for i in installed}})
    own = program_pids(progs, list(snap.processes), platform.rules)
    ids = window_ids(apps, key, installed)
    assigned, unmatched = assign_windows(apps, key, list(snap.windows), own, progs, ids)
    # an application's processes are the runs of its program that are its alone: a
    # process that is the program of several (one browser, several web apps), or that
    # shows windows of something else, is not -- those applications are running by their
    # windows, and stopping them closes those, never the shared process. A window found
    # by its app id does not make its process the application's either.
    count: dict[int, int] = {}
    for ps in own.values():
        for pid in ps:
            count[pid] = count.get(pid, 0) + 1
    window_owner: dict[int, set[str | None]] = {}
    for name, ws in assigned.items():
        for w in ws:
            window_owner.setdefault(w.pid, set()).add(name)
    for w in unmatched:
        window_owner.setdefault(w.pid, set()).add(None)

    statuses = []
    for app in apps:
        m = app.matcher(key)
        wins = assigned[app.name]
        pids = {pid for pid in own[app.name]
                if count[pid] == 1 and window_owner.get(pid, {app.name}) == {app.name}}
        pids_sorted = tuple(sorted(pids))
        launch = app.launcher(key)
        exe = next((w.exe for w in wins if w.exe), "") or next(
            (by_pid[p].exe for p in pids_sorted if p in by_pid and by_pid[p].exe), "") or (
            progs[app.name].exe or (launch.command[0] if launch.command else ""))   # not running: its program
        app_id = next((w.app_id for w in wins if w.app_id), "") or m.app_id or launch.entry
        statuses.append(AppStatus(name=app.name, configured=not (m.empty and progs[app.name].empty and not ids[app.name]),
                                  pids=pids_sorted, windows=tuple(wins), exe=exe, app_id=app_id))
    return ScanResult(displays=snap.displays, apps=tuple(statuses),
                      unmatched_windows=tuple(w for w in unmatched if w.in_taskbar),
                      desktops=snap.desktops, current_desktop=snap.current_desktop)


def _title_name(title: str) -> str:
    # "Inbox — Mozilla Thunderbird": the program's name is usually the last part
    for sep in (" — ", " – ", " - "):
        if sep in title:
            return title.rsplit(sep, 1)[1].strip()
    return title.strip()


def suggest_app(os_key: str, rules: ProgramRules, win: WindowInfo, proc: ProcessInfo | None,
                installed: InstalledApp | None, taken: set[str] = frozenset()) -> AppDefinition:
    """A new application made from an open window, program first (program.py): its
    installed entry, else the command line its process runs; and the window's app id."""
    name = (installed.name if installed else "") or _title_name(win.title) or win.process_name or win.app_id or "Application"
    base, n = name, 2
    while name in taken:
        name, n = f"{base} ({n})", n + 1

    if installed:
        launch = LaunchSpec(entry=installed.id)
        # the entry starts it through something else: its process says it is running. Not when
        # the window names the entry itself (a browser's web app): the process is the browser,
        # shared with every other web app, and would claim their windows too
        own_id = win.app_id and win.app_id.casefold() == installed.id.casefold()
        if proc and not own_id and not runs(program_of(launch, rules, installed.command), proc, rules):
            launch.process = proc.name
    elif proc and proc.cmdline:
        cmd = list(proc.cmdline)
        if proc.exe and not is_interpreter(cmd[0], rules):
            cmd[0] = proc.exe                 # the program's file, wherever it was started from
        launch = LaunchSpec(command=cmd)
    elif proc:
        launch = LaunchSpec(command=[proc.exe] if proc.exe else [], process=proc.name)
    else:
        launch = LaunchSpec()
    # an installed app's windows are claimed through it (window_ids): the app id only without one
    return AppDefinition(name=name, match={os_key: Matcher(app_id=win.app_id)} if win.app_id and not installed else {},
                         launch={os_key: launch} if not (launch.empty and not launch.process) else {})
