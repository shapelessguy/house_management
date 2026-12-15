"""An application is the program it runs, as in the old CyanManager (path, arguments,
proc_name): the same description starts it and tells whether it is running.

- a script (python3 foo.py args, or foo.py args): running when an interpreter's command
  line holds that script (same file name; same path when both are absolute) and its
  arguments after it -- so two runs of one script with other arguments are told apart;
- a program (a file, or an installed entry, whose command gives the program): running
  when a process runs that file, or has that name;
- `process` ("Runs as", the old proc_name) names the process when the command does not
  say it: an entry that starts something else, a launcher (a script too) that runs the real program...

Windows or not: a tray program or a script with no window is still running. What a run
starts is the application's too (a wrapper script's program, a launcher's children).
How file names and paths compare is the OS's business: `rules` (ports.ProgramRules).
Pure functions.
"""
from __future__ import annotations

from dataclasses import dataclass

from .models import LaunchSpec, ProcessInfo
from .ports import ProgramRules

def is_interpreter(path: str, rules: ProgramRules) -> bool:
    return rules.is_interpreter(path)


@dataclass(frozen=True)
class Program:
    exe: str = ""                       # the program's file, when the command gives it
    names: frozenset[str] = frozenset()  # process names (as rules.base_name gives them)
    script: tuple[str, ...] = ()        # a script and its arguments

    @property
    def empty(self) -> bool:
        return not (self.exe or self.names or self.script)


def program_of(spec: LaunchSpec, rules: ProgramRules, entry_command: str = "") -> Program:
    """What runs when `spec` starts. `entry_command`: the installed entry's command, for an entry."""
    cmd = list(spec.command) or ([*words, *spec.args] if spec.entry and (words := rules.entry_command(entry_command)) else [])
    exe, names, script = "", set(), ()
    if cmd:
        first = cmd[0]
        if is_interpreter(first, rules):
            rest = cmd[1:]
            while rest and rest[0].startswith("-"):      # python3 -u foo.py
                rest = rest[1:]
            script = tuple(rest)
        elif rules.is_script(first):
            script = tuple(cmd)
        else:
            exe = first if rules.is_absolute(first) else ""
            names.add(rules.base_name(first))
    if spec.process:
        names = {rules.base_name(spec.process)}
        script = ()             # a launcher script: what runs is the process named, not the script
    return Program(exe=exe, names=frozenset(n for n in names if n), script=script)


def runs(prog: Program, proc: ProcessInfo, rules: ProgramRules) -> bool:
    """Whether `proc` is a run of `prog`."""
    if prog.script:
        words = list(proc.cmdline)
        target = prog.script[0]
        for i, w in enumerate(words):
            if rules.base_name(w) != rules.base_name(target):
                continue
            if rules.is_absolute(w) and rules.is_absolute(target) and not rules.same_path(w, target):
                continue
            after = words[i + 1:]
            if all(a in after for a in prog.script[1:]):
                return True
        return False
    if prog.exe and proc.exe and rules.same_path(prog.exe, proc.exe):
        return True
    if prog.exe and proc.cmdline and is_interpreter(proc.cmdline[0], rules):
        # a wrapper script (/usr/bin/foo is a shell script): its shell runs it
        script = next((w for w in proc.cmdline[1:] if not w.startswith("-")), "")
        if script and rules.same_path(script, prog.exe):
            return True
    if prog.names:
        if rules.base_name(proc.name) in prog.names:
            return True
        if proc.exe and rules.base_name(proc.exe) in prog.names:
            return True
    return False
