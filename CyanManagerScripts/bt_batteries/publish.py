"""Publishes the charge of the wireless devices connected to this PC to CyanHouse
(POST /api/batteries, which needs the Controls right).

The devices are what UPower reports with a battery of their own (headphones, mice,
keyboards...; not the PC's own battery or mains): each is published as connected, with its
percentage. One seen on the last run and gone now is published once as disconnected, with
the last charge it had. Those last charges are kept in STATE between runs.

Signs in like outlook_sync/cyan_calendar.py: CyanManager's .env (CYANHOUSE_URL, and
user/token or INSTANCE_ID/INSTANCE_TOKEN).

    python publish.py --dry     prints what it would publish, sends nothing
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "outlook_sync"))
from cyan_calendar import _session  # noqa: E402

STATE = Path.home() / ".cache" / "cyanmanager" / "bt_batteries.json"


def connected_devices() -> dict[str, int]:
    """{device name: percent} for every UPower device with a battery of its own."""
    out = subprocess.run(["upower", "--dump"], capture_output=True, text=True, timeout=10).stdout
    found: dict[str, int] = {}
    for block in out.split("\n\n"):
        if not block.startswith("Device:") or "DisplayDevice" in block.splitlines()[0]:
            continue
        info = {}
        for line in block.splitlines()[1:]:
            k, sep, v = line.strip().partition(":")
            if sep:
                info.setdefault(k.strip(), v.strip())
        if info.get("power supply") != "no" or "percentage" not in info:
            continue
        if info.get("present") == "no":
            continue
        name = info.get("model") or info.get("native-path", "")
        try:
            found[name] = round(float(info["percentage"].rstrip("%").replace(",", ".")))
        except ValueError:
            continue
    return found


def main(dry: bool) -> None:
    now = connected_devices()
    try:
        last = json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        last = {}
    send = [{"name": n, "charge": c, "connected": True} for n, c in now.items()]
    send += [{"name": n, "charge": c, "connected": False} for n, c in last.items() if n not in now]
    if dry:
        print(json.dumps(send, indent=1))
        return
    if send:
        session, base = _session()
        for body in send:
            r = session.post(f"{base}/api/batteries", json=body, timeout=10)
            if r.status_code >= 400:
                raise SystemExit(f"{body['name']}: HTTP {r.status_code} {r.text[:200]}")
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(now), encoding="utf-8")


if __name__ == "__main__":
    main("--dry" in sys.argv[1:])
