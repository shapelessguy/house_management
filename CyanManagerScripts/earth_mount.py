#!/usr/bin/env python3
"""Keep cyanserver's EARTH share mounted on /mnt/EARTH for as long as this script runs: it
ends when the share is unmounted (by hand too), and stopping it (CyanManager's power
button, Ctrl+C, SIGTERM) unmounts it.

/etc/fstab has the share `noauto`: nothing mounts it by itself. Mounting goes through
sudo, so the FIDO USB key is touched each time, as for sudo in a terminal (pam_u2f,
/etc/u2f_mappings). Unmounting asks nothing: /etc/sudoers.d/earth-umount lets exactly
`umount /mnt/EARTH` run without a prompt. Notifications say when to touch the key and
how it went.

Unplugging the FIDO key unmounts it, as stopping does (checked every second).

When it is stopped it unmounts at once (no prompt, so it is quick). If the share is busy
(a program has a file or its working folder in it) it stays mounted: the notification
names who holds it, and a new copy of this script, in a unit of its own (systemd-run),
keeps watching, so CyanManager shows the app still running. (CyanManager kills an
application a few seconds after stopping it: this process itself cannot stay.)

    earth_mount.py           mount it and stay with it (already mounted: stay with that)
    earth_mount.py --umount  unmount it (the running script then ends)
    earth_mount.py --keep    stay with the mount, quietly (after a busy unmount)
"""
import glob
import os
import shutil
import signal
import subprocess
import sys
import time

MOUNTPOINT = "/mnt/EARTH"
POLL = 1          # seconds between looks at the mount and the key
UMOUNT_WAIT = 2   # seconds: CyanManager kills the script 3 s after stopping it
TITLE = "EARTH"
ASKPASS = "/usr/bin/ksshaskpass"   # only if the key is not touched: the password


def notify(text: str, urgent: bool = False) -> None:
    if sys.stderr.isatty() or not shutil.which("notify-send"):
        print(text, flush=True)
        return
    subprocess.run(["notify-send", "-a", "CyanManager", "-i", "drive-harddisk",
                    *(["-u", "critical"] if urgent else []), TITLE, text])


def refresh_views() -> None:
    """Tell Dolphin (KIO) that /mnt/EARTH changed: mounting over a folder sends no file
    event, so an open window would keep showing the old contents until reopened."""
    for folder in (MOUNTPOINT, os.path.dirname(MOUNTPOINT)):
        subprocess.run(["gdbus", "emit", "--session", "--object-path", "/", "--signal",
                        "org.kde.KDirNotify.FilesAdded", f"'file://{folder}'"], capture_output=True)


def key_plugged() -> bool:
    """A FIDO key is plugged in: a hidraw device whose report descriptor opens with
    the FIDO usage page (0xF1D0), whatever the key's maker."""
    for path in glob.glob("/sys/class/hidraw/hidraw*/device/report_descriptor"):
        try:
            with open(path, "rb") as f:
                if f.read(3) == b"\x06\xd0\xf1":
                    return True
        except OSError:
            pass
    return False


def is_mounted() -> bool:
    return subprocess.run(["mountpoint", "-q", MOUNTPOINT]).returncode == 0


def as_root(*command: str, timeout: float | None = None) -> tuple[bool, str]:
    """Through sudo, as in a terminal: its pam_u2f checks the key against the root-owned
    /etc/u2f_mappings. No terminal here: a password, if the key is not touched in time,
    is asked by the askpass dialog. (ok, the last line it said)"""
    env = {**os.environ, "SUDO_ASKPASS": ASKPASS}
    r = subprocess.run(["sudo", "-A", "--", *command], stdin=subprocess.DEVNULL,
                       capture_output=True, text=True, env=env, timeout=timeout)
    said = [l for l in (r.stderr or r.stdout or "").strip().splitlines() if "touch the FIDO" not in l]
    return r.returncode == 0, said[-1] if said else ""


def holders() -> str:
    """Who keeps the share busy: "kwrite (pid 123), bash (pid 456)" (this user's programs;
    root's are not visible without root)."""
    r = subprocess.run(["lsof", "-w", "-F", "pc", MOUNTPOINT], capture_output=True, text=True)
    found, pid = [], ""
    for line in r.stdout.splitlines():
        if line.startswith("p"):
            pid = line[1:]
        elif line.startswith("c") and pid:
            found.append(f"{line[1:]} (pid {pid})")
            pid = ""
    return ", ".join(found)


def umount() -> bool:
    """Unmount, saying how it went. True: it is not mounted any more."""
    if not is_mounted():
        notify(f"Not mounted: nothing to unmount on {MOUNTPOINT}.")
        return True
    try:
        ok, said = as_root("/usr/bin/umount", MOUNTPOINT, timeout=UMOUNT_WAIT)
    except subprocess.TimeoutExpired:
        ok, said = False, "the unmount did not answer"
    if ok:
        refresh_views()
        notify("Unmounted.")
        return True
    if "busy" in said:
        who = holders()
        notify(f"Still mounted: in use{' by ' + who if who else ''}. Close it and stop again.", urgent=True)
    else:
        notify(f"Not unmounted: {said}.", urgent=True)
    return not is_mounted()


def keep_watching() -> None:
    """A new copy of this script, in a unit of its own, staying with the mount: it outlives
    this process, which CyanManager is about to kill."""
    subprocess.run(["systemd-run", "--user", "--collect", "--quiet", "--unit",
                    f"earth-watch-{os.getpid()}", sys.executable, os.path.abspath(__file__), "--keep"],
                   capture_output=True)


def watch() -> int:
    had_key = key_plugged()
    while is_mounted():
        time.sleep(POLL)
        if key_plugged():
            had_key = True
        elif had_key:
            # the key was unplugged: unmount, as a stop does
            notify("USB key unplugged: unmounting.", urgent=True)
            raise Stop
    refresh_views()
    notify(f"{MOUNTPOINT} was unmounted.")
    return 0


class Stop(Exception):
    pass


def on_signal(*_):
    raise Stop


def main() -> int:
    if "--umount" in sys.argv[1:]:
        return 0 if umount() else 1

    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)
    signal.signal(signal.SIGHUP, on_signal)
    try:
        if "--keep" in sys.argv[1:]:
            return watch()
        if is_mounted():
            notify(f"Already mounted on {MOUNTPOINT}: kept until it is unmounted.")
        else:
            notify("Mounting: touch the USB key.")
            ok, said = as_root("/usr/bin/mount", MOUNTPOINT)
            if not ok or not is_mounted():
                notify(f"Not mounted: {said or 'the mount did not appear'}.", urgent=True)
                return 1
            refresh_views()
            notify(f"Mounted on {MOUNTPOINT}.")
        return watch()
    except Stop:
        signal.signal(signal.SIGTERM, signal.SIG_IGN)   # a second stop: not in the middle of this
        if not umount():
            keep_watching()
        return 0


if __name__ == "__main__":
    sys.exit(main())
