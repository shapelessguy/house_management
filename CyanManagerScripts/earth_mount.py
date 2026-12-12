#!/usr/bin/env python3
"""Keep cyanserver's EARTH share mounted on /mnt/EARTH for as long as this script runs: it
ends when the share is unmounted (by hand too), and stopping it (CyanManager's power
button, Ctrl+C, SIGTERM) unmounts it.

/etc/fstab has the share `noauto`: nothing mounts it by itself. Mounting goes through
sudo, so the FIDO USB key is touched each time, as for sudo in a terminal (pam_u2f,
/etc/u2f_mappings). Unmounting asks nothing: /etc/sudoers.d/earth-umount lets exactly
`umount /mnt/EARTH` run without a prompt. Notifications say when to touch the key and
how it went.

When it is stopped, the unmount runs in a unit of its own (systemd-run): CyanManager ends
what is left of an application a few seconds after stopping it, and waiting for the key
takes longer than that.

    earth_mount.py           mount it and stay with it (already mounted: stay with that)
    earth_mount.py --umount  unmount it (the running script then ends)
"""
import os
import shutil
import signal
import subprocess
import sys
import time

MOUNTPOINT = "/mnt/EARTH"
POLL = 3          # seconds between looks at the mount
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


def is_mounted() -> bool:
    return subprocess.run(["mountpoint", "-q", MOUNTPOINT]).returncode == 0


def as_root(*command: str) -> tuple[bool, str]:
    """Through sudo, as in a terminal: its pam_u2f checks the key against the root-owned
    /etc/u2f_mappings. No terminal here: a password, if the key is not touched in time,
    is asked by the askpass dialog. (ok, the last line it said)"""
    env = {**os.environ, "SUDO_ASKPASS": ASKPASS}
    r = subprocess.run(["sudo", "-A", "--", *command], stdin=subprocess.DEVNULL,
                       capture_output=True, text=True, env=env)
    said = [l for l in (r.stderr or r.stdout or "").strip().splitlines() if "touch the FIDO" not in l]
    return r.returncode == 0, said[-1] if said else ""


def umount() -> int:
    if not is_mounted():
        notify(f"Not mounted: nothing to unmount on {MOUNTPOINT}.")
        return 0
    ok, said = as_root("/usr/bin/umount", MOUNTPOINT)
    if ok:
        refresh_views()
        notify("Unmounted.")
        return 0
    notify(f"Not unmounted: {said}.", urgent=True)
    return 1


def umount_detached() -> None:
    """umount(), in a unit of its own: it outlives this process and CyanManager's stop."""
    subprocess.run(["systemd-run", "--user", "--collect", "--quiet", "--unit",
                    f"earth-umount-{os.getpid()}", sys.executable, os.path.abspath(__file__), "--umount"],
                   capture_output=True)


class Stop(Exception):
    pass


def on_signal(*_):
    raise Stop


def main() -> int:
    if "--umount" in sys.argv[1:]:
        return umount()

    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)
    signal.signal(signal.SIGHUP, on_signal)
    try:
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
        while is_mounted():
            time.sleep(POLL)
        refresh_views()
        notify(f"{MOUNTPOINT} was unmounted.")
        return 0
    except Stop:
        umount_detached()
        return 0


if __name__ == "__main__":
    sys.exit(main())
