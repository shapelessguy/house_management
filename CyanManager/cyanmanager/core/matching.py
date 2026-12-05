"""Which processes and windows belong to which application, program first (program.py):
an application's processes are the runs of its program; its windows are the windows of
those processes, or of its app id, kept only if their title fits its keywords. Pure functions.
"""
from __future__ import annotations

import re

from .models import AppDefinition, InstalledApp, LaunchSpec, Matcher, ProcessInfo, WindowInfo
from .ports import ProgramRules
from .program import Program, program_of, runs


def _same(a: str, b: str) -> bool:
    return a.casefold() == b.casefold()


def title_ok(m: Matcher, title: str) -> bool:
    if not m.title:
        return True
    try:
        return re.search(m.title, title) is not None
    except re.error:          # a regex being written: it matches nothing yet
        return False


def programs(apps: list[AppDefinition], os_key: str, rules: ProgramRules,
             exec_lines: dict[str, str] | None = None) -> dict[str, Program]:
    """Each application's program; `exec_lines`: installed app id or name (casefolded) -> its command.
    Without a program of its own, the installed entry its app id names (what Start runs then)."""
    exec_lines = exec_lines or {}
    out = {}
    for a in apps:
        spec = a.launcher(os_key)
        if spec.empty and not spec.process and a.matcher(os_key).app_id.casefold() in exec_lines:
            spec = LaunchSpec(entry=a.matcher(os_key).app_id)
        out[a.name] = program_of(spec, rules, exec_lines.get(spec.entry.casefold(), ""))
    return out


def window_ids(apps: list[AppDefinition], os_key: str, installed: list[InstalledApp] | None = None) -> dict[str, set[str]]:
    """The app ids (casefolded) each application's windows report. An installed app's `id`
    is what its windows report as their app_id (the platform's contract), so an application whose program is an installed app claims
    that app's windows with nothing more; the matcher's own app_id adds to it.
    The program's entry may be written by id or by name."""
    by_name = {i.name.casefold(): i.id for i in installed or ()}
    out = {}
    for a in apps:
        ids = set()
        if a.matcher(os_key).app_id:
            ids.add(a.matcher(os_key).app_id.casefold())
        entry = a.launcher(os_key).entry
        if entry:
            ids.add(entry.casefold())
            if entry.casefold() in by_name:
                ids.add(by_name[entry.casefold()].casefold())
        out[a.name] = ids
    return out


def program_pids(progs: dict[str, Program], processes: list[ProcessInfo], rules: ProgramRules) -> dict[str, set[int]]:
    """Each application's processes: the runs of its program, and what they started (a
    process goes to the application of its nearest ancestor that is a run, if that run
    is of one application only)."""
    direct = {name: {p.pid for p in processes if runs(prog, p, rules)} if not prog.empty else set()
              for name, prog in progs.items()}
    runs_of: dict[int, list[str]] = {}
    for name, ps in direct.items():
        for pid in ps:
            runs_of.setdefault(pid, []).append(name)
    parent = {p.pid: p.ppid for p in processes}
    out = {name: set(ps) for name, ps in direct.items()}
    for p in processes:
        if p.pid in runs_of:
            continue
        seen, pid = set(), parent.get(p.pid, 0)
        while pid and pid not in seen and pid not in runs_of:
            seen.add(pid)
            pid = parent.get(pid, 0)
        if pid in runs_of and len(runs_of[pid]) == 1:
            out[runs_of[pid][0]].add(p.pid)
    return out


def window_score(m: Matcher, win: WindowInfo, own_pid: bool = False, title_only: bool = False,
                 ids: set[str] | None = None) -> int:
    """0: not this application's window; else higher = surer (its own process beats
    its app id; each title keyword met counts), so the best application wins.
    `ids`: the app ids its windows report (window_ids; default: the matcher's).
    `title_only`: the application has neither program nor app id, so its title
    keywords alone pick its window (as the old window_kw)."""
    if ids is None:
        ids = {m.app_id.casefold()} if m.app_id else set()
    score = 20 if own_pid else 0
    if win.app_id and win.app_id.casefold() in ids:
        score += 10
    if not score and not (title_only and m.title):
        return 0
    if not title_ok(m, win.title):
        return 0
    return score + (1 if m.title else 0)


def assign_windows(apps: list[AppDefinition], os_key: str, windows: list[WindowInfo],
                   pids: dict[str, set[int]], progs: dict[str, Program] | None = None,
                   ids: dict[str, set[str]] | None = None,
                   ) -> tuple[dict[str, list[WindowInfo]], list[WindowInfo]]:
    """Each window to the application that claims it best (ties: the first in `apps`),
    or to the unmatched list. `pids`: each application's processes (program_pids)."""
    progs = progs or {}
    ids = ids if ids is not None else window_ids(apps, os_key)
    assigned: dict[str, list[WindowInfo]] = {a.name: [] for a in apps}
    unmatched: list[WindowInfo] = []
    for win in windows:
        best, best_score = None, 0
        for app in apps:
            m = app.matcher(os_key)
            prog = progs.get(app.name)
            title_only = (prog is None or prog.empty) and not ids[app.name]
            s = window_score(m, win, win.pid in pids.get(app.name, ()), title_only, ids[app.name])
            if s > best_score:
                best, best_score = app, s
        if best is None:
            unmatched.append(win)
        else:
            assigned[best.name].append(win)
    return assigned, unmatched
