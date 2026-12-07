"""Programs as administrator on Linux, without a prompt at start or at launch: through the
admin launcher (admin_run.py), installed root's with a polkit rule that lets the user run
it without a password. It runs only what the registry lists, and only root can change it
or the registry: what CyanManager's own code (in the user's folder) may do changes nothing.

The password is asked when an application to run as administrator that is new or changed
is saved (common/admin.AdminLauncher.register): one pkexec writes the registry and installs
the launcher and its rule, when they are not there or not this version's. A launcher out
of date refuses until then (a launch says so).

No admin helper on Linux: KWin moves every window and takes every input, root's too.
"""
from __future__ import annotations

import getpass
import json
import os
import subprocess
from pathlib import Path

from . import admin_run

LAUNCHER = admin_run.INSTALLED
RULE = Path("/etc/polkit-1/rules.d/49-cyanmanager-admin-run.rules")
# what an older CyanManager wrote ("admin-prompt off": its helper, from the user's folder, as root): removed
OLD_RULE = Path("/etc/polkit-1/rules.d/49-cyanmanager-admin.rules")

_WHY = {126: "the password prompt was dismissed", 127: "not authorized"}

# run as root (python3 -I -c), the files on its stdin: each written whole or not at all
_INSTALL = """
import json, os, sys, tempfile
d = json.loads(sys.stdin.read())
def put(path, text, mode):
    folder = os.path.dirname(path)
    os.makedirs(folder, mode=0o755, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=".cyanmanager-")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    os.chown(tmp, 0, 0)
    os.chmod(tmp, mode)
    os.replace(tmp, path)
for path, text, mode in d["files"]:
    put(path, text, mode)
for path in d["remove"]:
    try:
        os.remove(path)
    except FileNotFoundError:
        pass
"""


def _source() -> str:
    return Path(admin_run.__file__).read_text(encoding="utf-8")


def _rule() -> str:
    user = getpass.getuser()
    return f"""// CyanManager's admin launcher without a password, for {user} in their active local session:
// it runs only what {admin_run.REGISTRY} registers, and only root can change either.
// Written when an application to run as administrator is saved in CyanManager.
polkit.addRule(function(action, subject) {{
    if (action.id == "org.freedesktop.policykit.exec" &&
        action.lookup("program") == {json.dumps(str(LAUNCHER))} &&
        subject.user == {json.dumps(user)} && subject.local && subject.active) {{
        return polkit.Result.YES;
    }}
}});
"""


def up_to_date() -> bool:
    """The launcher installed, root's, and this version's."""
    try:
        st = os.stat(LAUNCHER)
        return st.st_uid == 0 and not st.st_mode & 0o022 and LAUNCHER.read_text(encoding="utf-8") == _source()
    except OSError:
        return False


class EtcRegistry:
    """The commands allowed to run as root (common/admin.AdminRegistry); writing it also
    installs the launcher and its rule."""

    def __init__(self, path: Path = admin_run.REGISTRY):
        self.path = path

    def read(self) -> list[dict]:
        try:
            return admin_run.read_registry(self.path)
        except admin_run.Refused as e:
            raise RuntimeError(str(e)) from None

    def up_to_date(self) -> bool:
        return up_to_date()

    def write(self, commands: list[dict]) -> None:
        files = [(str(self.path), json.dumps({"commands": commands}, indent=2, ensure_ascii=False) + "\n", 0o644),
                 (str(LAUNCHER), _source(), 0o755),
                 (str(RULE), _rule(), 0o644)]
        payload = json.dumps({"files": files, "remove": [str(OLD_RULE)]})
        r = subprocess.run(["pkexec", "/usr/bin/python3", "-I", "-c", _INSTALL], input=payload,
                           capture_output=True, text=True)
        if r.returncode:
            why = _WHY.get(r.returncode, r.stderr.strip().splitlines()[-1] if r.stderr.strip() else f"exit {r.returncode}")
            raise RuntimeError(f"not registered to run as administrator: {why}")


class PkexecRunner:
    """What common/admin.AdminLauncher sends "launch" to: the launcher, through pkexec (no
    prompt: its rule)."""

    def call(self, name: str, spec) -> None:
        if name != "launch":
            raise RuntimeError(f"the admin launcher does not do {name!r}")
        if not up_to_date():
            raise RuntimeError("the admin launcher is not installed, or out of date: save the application in "
                               "CyanManager's page (the password installs it)")
        r = subprocess.run(["pkexec", str(LAUNCHER)], input=json.dumps(spec.to_dict()), capture_output=True,
                           text=True, timeout=180)
        if r.returncode:
            raise RuntimeError(_WHY.get(r.returncode) or r.stderr.strip() or f"the admin launcher failed (exit {r.returncode})")
