"""A hardware monitor plugin for trying plugins out: it reads this same PC, as if it were
another machine ("Loopback"), so its lines can be laid next to this PC's own.

It plays a machine on a poor link: connecting takes CONNECT seconds (the first fetch()), then
it stays connected UP seconds and drops for DOWN seconds, over and over; while it is down,
fetch() raises, as a lost SSH session would.

Set it as the Hardware Monitor's "Plugin": plugins/loopback.py (from the config folder).
A real one would read another machine here: over SSH (paramiko, or `ssh host cat
/proc/loadavg`), an HTTP API, a serial port...
"""
import math
import time

import psutil

MACHINE = "Loopback"
CONNECT = 4.0       # seconds to connect, at the start
UP, DOWN = 10.0, 5.0

connected_at = None


def connect():
    """Slow, as an SSH login is."""
    global connected_at
    time.sleep(CONNECT)
    connected_at = time.monotonic()
    psutil.cpu_percent()        # its first answer is since now


def fetch():
    """Called by CyanManager at every reading, in this plugin's own thread."""
    if connected_at is None:
        connect()
    since = (time.monotonic() - connected_at) % (UP + DOWN)
    if since >= UP:
        raise ConnectionError(f"{MACHINE}: connection lost (back in {UP + DOWN - since:.0f} s)")
    mem = psutil.virtual_memory()
    return {
        MACHINE: [
            {"id": "cpu:load", "group": "CPU", "name": "CPU usage", "unit": "%", "value": psutil.cpu_percent()},
            {"id": "mem:load", "group": "Memory", "name": "Memory usage", "unit": "%", "value": mem.percent},
            {"id": "mem:used", "group": "Memory", "name": "Memory used", "unit": "B", "value": mem.total - mem.available},
            # invented: a fan that goes up and down once a minute
            {"id": "fan:case", "group": "Board", "name": "Case fan", "unit": "RPM",
             "value": round(900 + 300 * math.sin(time.time() / 60 * 2 * math.pi))},
        ]
    }
