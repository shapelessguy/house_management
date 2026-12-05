"""The admin helper on Linux (common/admin.py): started as root through pkexec (polkit's
prompt), it starts the programs marked "as administrator". It does nothing else: KWin moves
every window and takes every input, root's too.

A program it starts runs as root, with root's home and none of the user's session (no
screen, sound or session bus): command-line tools and scripts, not windowed programs.

Without a password (set_prompt(False)): a polkit rule lets the user, in their active local
session, run this Python with the helper's command line as root without asking. The
helper's code is in the user's folder: any program running as the user can then become
root without a password (as passwordless sudo) - the user's choice.
"""
from __future__ import annotations

import getpass
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

MODULE = __name__
RULES = Path("/etc/polkit-1/rules.d/49-cyanmanager-admin.rules")


def spawn(args: list[str]):
    """This Python as root; pkexec asks for the password through Plasma's polkit agent."""
    if shutil.which("pkexec") is None:
        raise RuntimeError("pkexec not found (polkit)")
    p = subprocess.Popen(["pkexec", sys.executable, *args], stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)

    def failed() -> str | None:     # pkexec becomes the helper: it ends only if refused or broken
        if p.poll() is None:
            return None
        return {126: "the password prompt was dismissed", 127: "not authorized"}.get(
            p.returncode, f"pkexec ended (exit {p.returncode})")
    return failed


def _rule() -> str:
    from ..common.admin import BOOT, ROOT
    programs = sorted({sys.executable, os.path.realpath(sys.executable)})
    args = f" -c {BOOT} {ROOT} {MODULE} "        # what spawn() gives pkexec, up to the pipe's address
    return f"""// CyanManager's admin helper as root without a password, for {getpass.getuser()} in their session.
// Written by `python -m cyanmanager admin-prompt off`; `admin-prompt on` removes it.
polkit.addRule(function(action, subject) {{
    if (action.id == "org.freedesktop.policykit.exec" && subject.user == {json.dumps(getpass.getuser())} &&
        subject.local && subject.active &&
        {json.dumps(programs)}.indexOf(action.lookup("program")) >= 0 &&
        action.lookup("command_line").indexOf({json.dumps(args)}) > 0) {{
        return polkit.Result.YES;
    }}
}});
"""


def set_prompt(on: bool) -> str:
    """Whether starting the helper asks for the password: the rule removed or written
    (as root: pkexec asks this once)."""
    if on:
        r = subprocess.run(["pkexec", "rm", "-f", str(RULES)], capture_output=True, text=True)
        if r.returncode:
            raise RuntimeError(f"the rule was not removed: {r.stderr.strip() or r.returncode}")
        return f"the admin helper asks for the password again ({RULES} removed)"
    with tempfile.NamedTemporaryFile("w", suffix=".rules", delete=False) as f:
        f.write(_rule())
    try:
        r = subprocess.run(["pkexec", "install", "-m", "644", f.name, str(RULES)], capture_output=True, text=True)
    finally:
        os.unlink(f.name)
    if r.returncode:
        raise RuntimeError(f"the rule was not written: {r.stderr.strip() or r.returncode}")
    return f"the admin helper starts without a password ({RULES})"


def helper_main(address: str, key: str) -> None:
    import signal
    from ..common.admin import serve
    from .launcher import DesktopLauncher
    signal.signal(signal.SIGCHLD, signal.SIG_IGN)   # the programs it starts are reaped when they end
    serve(address, key, {}, DesktopLauncher().launch)
