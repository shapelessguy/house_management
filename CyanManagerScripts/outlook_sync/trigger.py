"""CyanManager trigger: time for "Outlook sync" (Windows).

CyanManager calls check() every `interval` seconds (120 in the profile). It is true when
- Outlook is running (the sync reads it through COM, and would otherwise start it), and
- the Cisco VPN is not connected: its adapter ("Cisco AnyConnect Virtual Miniport Adapter")
  is not Up.
sync.py then sends the calendar only if it changed since its last sync.

    python trigger.py        says what check() would see now
"""
from __future__ import annotations

import subprocess

import psutil

VPN_ADAPTER = "*AnyConnect*"
_last_why: str | None = None


def outlook_running() -> bool:
    return any((p.info["name"] or "").lower() == "outlook.exe" for p in psutil.process_iter(["name"]))


def vpn_up() -> bool:
    """Whether the Cisco adapter is Up (Disabled or Disconnected when the VPN is off)."""
    r = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command",
         f"@(Get-NetAdapter -InterfaceDescription '{VPN_ADAPTER}' -IncludeHidden -ErrorAction SilentlyContinue"
         " | Where-Object Status -eq 'Up').Count"],
        capture_output=True, text=True, timeout=30, creationflags=subprocess.CREATE_NO_WINDOW)
    if r.returncode != 0 or not r.stdout.strip().isdigit():
        raise RuntimeError(f"could not read the network adapters: {r.stderr.strip() or r.stdout.strip()}")
    return int(r.stdout.strip()) > 0


def why_not() -> str:
    """Why not to sync now; "" to sync."""
    if not outlook_running():
        return "Outlook is not running"
    if vpn_up():
        return "on the Cisco VPN"
    return ""


def check() -> bool:
    global _last_why
    why = why_not()
    if why != _last_why:                 # say it when it changes, not every 2 minutes
        print(f"waiting: {why}" if why else "Outlook running, no VPN: syncing every check")
        _last_why = why
    return not why


if __name__ == "__main__":
    why = why_not()
    print(f"would wait: {why}" if why else "would sync now")
