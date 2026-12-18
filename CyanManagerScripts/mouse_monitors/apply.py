#!/usr/bin/env python3
"""The monitor profile for where the desk's hub (and the mouse on it) is: CyanManager's
"Desk USB hub for monitors" function, fired by trigger.py next to it.

The hub plugged in: the Normal profile; pulled out: Work. Applied through
CyanManager's API (what MONITORS_NORMAL / MONITORS_WORK, Ctrl+Alt+Meta+Left / Right, do).
It looks for the hub itself when it runs, so it is right even if it came and went
again since the trigger fired.

    python apply.py          applies the profile for now
"""
from __future__ import annotations

import sys
import urllib.error
import urllib.parse
import urllib.request

from trigger import plugged

API = "http://127.0.0.1:8765"
WITH_HUB, WITHOUT_HUB = "Normal", "Work"


def main() -> int:
    profile = WITH_HUB if plugged() else WITHOUT_HUB
    url = f"{API}/api/devices/monitor-profiles/{urllib.parse.quote(profile)}/apply"
    try:
        with urllib.request.urlopen(urllib.request.Request(url, method="POST"), timeout=30):
            pass
    except urllib.error.HTTPError as e:
        print(f"{profile}: CyanManager said {e.code}: {e.read().decode(errors='replace')}", file=sys.stderr)
        return 1
    except OSError as e:
        print(f"{profile}: could not reach CyanManager: {e}", file=sys.stderr)
        return 1
    print(f"monitor profile {profile} applied")
    return 0


if __name__ == "__main__":
    sys.exit(main())
