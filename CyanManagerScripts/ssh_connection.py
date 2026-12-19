#!/usr/bin/env python3
"""Hold the shared SSH connection to cyanserver open, in the background (no window),
for as long as this script runs: it ends when the connection closes, and stopping it
(CyanManager's power button, Ctrl+C, SIGTERM) closes the connection.

~/.ssh/config gives `Host cyanserver` a shared connection (ControlMaster auto,
ControlPath): while it is open, every `ssh cyanserver ...` (Claude's included) goes
through it without asking again.

Opening it needs the FIDO USB key: a desktop notification says to touch it, others
say how it went and when it closes. Only if the key wants a PIN (or a passphrase)
does a dialog ask for it. From a terminal, the prompts are in the terminal instead.

Unplugging the FIDO key closes the connection (checked every second).

    ssh_connection.py           open it and stay with it (one already open: stay with that one)
    ssh_connection.py --close   close it (the running script then ends)
"""
import glob
import os
import shutil
import signal
import subprocess
import sys
import time

HOST = "cyanserver"
DIALOG = "/usr/bin/ksshaskpass"
POLL = 1          # seconds between looks at the connection and the key
OPEN_WAIT = 120   # seconds given to touch the key (and type a PIN)


def askpass() -> None:
    """Run by ssh as its SSH_ASKPASS. "Touch the key" (SSH_ASKPASS_PROMPT=none) is
    only a notice, and the notification already gave it: no window. A real question
    (the key's PIN) goes to the dialog."""
    if os.environ.get("SSH_ASKPASS_PROMPT") == "none":
        return
    os.execv(DIALOG, [DIALOG, *sys.argv[1:]])


def notify(text: str, urgent: bool = False) -> None:
    if sys.stderr.isatty() or not shutil.which("notify-send"):
        print(text, flush=True)
        return
    subprocess.run(["notify-send", "-a", "CyanManager", "-i", "network-connect",
                    *(["-u", "critical"] if urgent else []), "SSH cyanserver", text])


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


def is_open() -> bool:
    return subprocess.run(["ssh", "-O", "check", HOST], capture_output=True).returncode == 0


def close() -> None:
    subprocess.run(["ssh", "-O", "exit", HOST], capture_output=True)


def end(master: subprocess.Popen, own_group: bool) -> None:
    """End ssh and what it started: an ssh-sk-helper still waiting for a key touch
    outlives ssh and keeps its stderr open, which would hang communicate()."""
    try:
        if own_group:
            os.killpg(master.pid, signal.SIGTERM)
        elif master.poll() is None:
            master.terminate()
    except ProcessLookupError:
        pass


class Stop(Exception):
    pass


def on_signal(*_):
    raise Stop


def main() -> int:
    if os.environ.get("CM_SSH_ASKPASS"):
        askpass()
        return 0

    if "--close" in sys.argv[1:]:
        if is_open():
            close()
            notify(f"Connection to {HOST} closed.")
        else:
            notify(f"No connection to {HOST} is open.")
        return 0

    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)
    signal.signal(signal.SIGHUP, on_signal)
    master = None
    master_group = False
    try:
        if is_open():
            notify(f"The connection to {HOST} is already open: kept until it closes.")
        else:
            tty = sys.stdin.isatty()
            master_group = not tty
            env = {**os.environ, "CM_SSH_ASKPASS": "1", "SSH_ASKPASS": os.path.abspath(__file__)}
            notify(f"Opening the connection to {HOST}: touch the USB key.")
            # the connection itself, in the foreground: no ControlPersist, it lives as long
            # as this process; keepalives notice a dead link (server down, network gone)
            master = subprocess.Popen(
                ["ssh", "-M", "-N", "-o", "ControlPersist=no", "-o", "ServerAliveInterval=30",
                 "-o", "ServerAliveCountMax=3", HOST],
                env=env, stdin=None if tty else subprocess.DEVNULL,
                stderr=None if tty else subprocess.PIPE, text=True, start_new_session=not tty)
            deadline = time.monotonic() + OPEN_WAIT
            while not is_open():
                if master.poll() is not None or time.monotonic() > deadline:
                    end(master, own_group=not tty)
                    try:
                        out = master.communicate(timeout=5)[1] if not tty else ""
                    except subprocess.TimeoutExpired:
                        out = ""
                    err = (out or "").strip().splitlines()
                    notify(f"Could not connect to {HOST}{': ' + err[-1] if err else ''}.", urgent=True)
                    return 1
                time.sleep(0.5)
            notify(f"Connected to {HOST}: open until this is stopped.")

        had_key = key_plugged()
        while (master.poll() is None) if master else is_open():
            time.sleep(POLL)
            if key_plugged():
                had_key = True
            elif had_key:
                # the key was unplugged: drop the connection
                notify(f"USB key unplugged: closing the connection to {HOST}.", urgent=True)
                raise Stop
        notify(f"The connection to {HOST} closed.")
        return 0
    except Stop:
        close()
        if master:
            try:
                master.wait(5)
            except subprocess.TimeoutExpired:
                master.kill()
            end(master, own_group=master_group)
        notify(f"Connection to {HOST} closed.")
        return 0


if __name__ == "__main__":
    sys.exit(main())
