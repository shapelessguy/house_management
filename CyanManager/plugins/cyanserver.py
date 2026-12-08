"""Hardware monitor plugin: cyanserver's CPU, memory, disks (space, reads and writes) and
network, from CyanHouse: GET <CYANHOUSE_URL>/api/system/stats, which reads them on the server
(CyanHouse/api/services/system_stats.py) and answers with sensors already in the hardware
monitor's shape.

It signs in as this instance, as the CyanHouse service does (CYANHOUSE_URL, INSTANCE_ID and
INSTANCE_TOKEN in the config folder's .env); that user needs `"system_stats": true` in its
permissions (users.json, on the server). No SSH: nothing kept open, no key to touch.

If the API does not answer (the server rebooting, the network), fetch() raises, and the
sensors stop until it answers again.

Add it to the Hardware Monitor's "Plugins": plugins/cyanserver.py.
"""
from pathlib import Path

import requests

from cyanmanager.core.env import read_env

MACHINE = "cyanserver"
TIMEOUT = 5.0       # seconds an answer may take

session = requests.Session()


def fetch():
    env = read_env(Path(__file__).resolve().parent.parent)     # read each time: an edit counts at once
    url, user, token = env.get("CYANHOUSE_URL"), env.get("INSTANCE_ID"), env.get("INSTANCE_TOKEN")
    if not (url and user and token):
        raise RuntimeError("set CYANHOUSE_URL, INSTANCE_ID and INSTANCE_TOKEN in .env")
    r = session.get(f"{url.rstrip('/')}/api/system/stats", auth=(user, token), timeout=TIMEOUT)
    if r.status_code == 403:
        raise RuntimeError(f'{user} may not read the stats: "system_stats": true in its permissions (users.json)')
    r.raise_for_status()
    return {MACHINE: r.json()["sensors"]}


def close():
    """CyanManager stopping."""
    session.close()
