#!/usr/bin/python3 -I
"""CyanManager's admin launcher on Linux: runs, as root, a program marked "as administrator",
if it is registered. Installed root's as /usr/local/libexec/cyanmanager-admin-run (this
file, unchanged), with a polkit rule that lets the user, in their active local session,
run it through pkexec without a password: it runs nothing else than what is registered,
and only root can change it or the registry.

    pkexec /usr/local/libexec/cyanmanager-admin-run  < {the application's LaunchSpec, JSON}

The registry, /etc/cyanmanager/admin-commands.json, is written through pkexec when an
application to run as administrator is saved (the password then): {"commands": [{"app":
its name, "run": what resolve() gave}]}.

CyanManager imports this file for resolve(): what runs is worked out by the same code on
both sides. It imports nothing of CyanManager, the copy root runs being outside the
user's folder: only the standard library.

A program it starts runs as root, with root's home and none of the user's session (no
screen, sound or session bus): command-line tools and scripts, not windowed programs.
"""
from __future__ import annotations

import configparser
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

INSTALLED = Path("/usr/local/libexec/cyanmanager-admin-run")
REGISTRY = Path("/etc/cyanmanager/admin-commands.json")
# the system's, never the user's (that the user could change)
SYSTEM_DATA_DIRS = [Path("/usr/local/share"), Path("/usr/share"), Path("/var/lib/flatpak/exports/share")]
SYSTEM_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"


class Refused(Exception):
    pass


def _entry_path(entry_id: str) -> Path | None:
    """The system's .desktop file of an entry id (kde-org.kde.foo -> applications/kde/org.kde.foo.desktop too)."""
    for base in SYSTEM_DATA_DIRS:
        apps = base / "applications"
        direct = apps / f"{entry_id}.desktop"
        if direct.is_file():
            return direct
        if "-" in entry_id and apps.is_dir():
            for path in apps.rglob("*.desktop"):
                if str(path.relative_to(apps))[: -len(".desktop")].replace(os.sep, "-") == entry_id:
                    return path
    return None


def _read_entry(path: Path) -> dict[str, str]:
    parser = configparser.RawConfigParser(interpolation=None, strict=False)
    parser.optionxform = str
    try:
        parser.read(path, encoding="utf-8")
    except (configparser.Error, UnicodeDecodeError, OSError):
        return {}
    return dict(parser.items("Desktop Entry")) if parser.has_section("Desktop Entry") else {}


def _protected(path: str) -> bool:
    """Only root can change it."""
    st = os.stat(path)
    return st.st_uid == 0 and not st.st_mode & 0o022


def _fingerprints(words: list[str]) -> dict[str, str]:
    """The files among the words that the user could change, by real path, with the SHA-256
    of what is in them: a script registered as it was, not as it may become."""
    out = {}
    for w in words:
        if not (os.path.isabs(w) and os.path.isfile(w)):
            continue
        real = os.path.realpath(w)
        if _protected(real):
            continue
        h = hashlib.sha256()
        with open(real, "rb") as f:
            for block in iter(lambda: f.read(1 << 20), b""):
                h.update(block)
        out[real] = h.hexdigest()
    return out


def resolve(spec: dict) -> dict:
    """What running a LaunchSpec (as a dict) as root runs: {"argv", "cwd", "files"}."""
    args, cwd = list(spec.get("args") or []), spec.get("cwd") or ""
    if spec.get("entry"):
        path = _entry_path(spec["entry"])
        if path is None:
            raise Refused(f"no desktop entry {spec['entry']!r} installed for the whole system "
                          "(as administrator: not one of the user's own; give its command instead)")
        entry = _read_entry(path)
        try:
            words = shlex.split(entry.get("Exec", ""))
        except ValueError:
            words = entry.get("Exec", "").split()
        words = [w for w in words if not re.fullmatch(r"%[a-zA-Z]", w)]
        if not words:
            raise Refused(f"{spec['entry']}: its desktop entry has no Exec")
        argv, cwd = [*words, *args], cwd or entry.get("Path") or ""
    elif spec.get("command"):
        argv = list(spec["command"])
    else:
        raise Refused("nothing to start")
    exe = argv[0]
    if "/" not in exe:
        exe = shutil.which(exe, path=SYSTEM_PATH)
        if exe is None:
            raise Refused(f"{argv[0]} not found in the system's folders (as administrator: give its full path)")
    elif not os.path.isabs(exe):
        if not cwd:
            raise Refused(f"{exe}: a relative path needs a folder (as administrator: give its full path)")
        exe = os.path.normpath(os.path.join(cwd, exe))
    if not os.path.isfile(exe):
        raise Refused(f"{exe} not found")
    argv[0] = exe
    return {"argv": argv, "cwd": cwd, "files": _fingerprints(argv)}


def read_registry(path: Path = REGISTRY) -> list[dict]:
    try:
        st = os.stat(path)
    except FileNotFoundError:
        return []
    if st.st_uid != 0 or st.st_mode & 0o022:
        raise Refused(f"{path} is not root's alone: not trusted")
    return list(json.loads(path.read_text(encoding="utf-8")).get("commands", []))


def check(run: dict, commands: list[dict]) -> None:
    """Raises unless `run` is registered as it is now."""
    if any(c.get("run") == run for c in commands):
        return
    changed = any({**c.get("run", {}), "files": None} == {**run, "files": None} for c in commands)
    why = "it changed since it was registered" if changed else "not registered to run as administrator"
    raise Refused(f"{run['argv'][0]}: {why} (save the application in CyanManager's page: the password registers it)")


def main() -> int:
    try:
        if os.geteuid() != 0:
            raise Refused("run it through pkexec")
        run = resolve(json.loads(sys.stdin.read()))
        check(run, read_registry())
        subprocess.Popen(run["argv"], cwd=run["cwd"] or None, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True, close_fds=True)
    except (Refused, OSError, ValueError) as e:
        print(e, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
