"""Publishes the charge of the wireless devices connected to this PC to CyanHouse
(POST /api/batteries, which needs the Controls right).

The devices are what UPower reports with a battery of their own (headphones, mice,
keyboards...; not the PC's own battery or mains): each is published as connected, with its
percentage. One seen on the last run and gone now is published once as disconnected, with
the last charge it had. Those last charges are kept in STATE between runs.

On Windows the devices are the Bluetooth ones, with the charge Settings shows (windows_bt.py),
the Poly headset behind a Poly BT700 USB adapter (poly_bt700.py), and the mouse behind the
Logitech Lightspeed receiver, the G502 X PLUS (logitech_hidpp.py). On Linux the AULA F99 Pro
keyboard behind its 2.4G dongle is added too (aula_f99.py asks it), since UPower does not see it.

Signs in like outlook_sync/cyan_calendar.py: CyanManager's .env (CYANHOUSE_URL, and
user/token or INSTANCE_ID/INSTANCE_TOKEN).

On the Cisco VPN (Windows) nothing is sent: no connection to CyanHouse is even tried.
Otherwise CyanHouse may still be out of reach: it is given TIMEOUT seconds, name lookup
and connection together, and is otherwise declared unreachable (on the VPN the connection
does open, but to its HTTPS proxy, whose certificate fails at once); the last charges are then
kept, to be published on the next run that gets through. Each failure goes to
bt_batteries.log next to this file, only when it differs from the last run's outcome (no
line every 10 s while on the VPN); getting through again is logged once too.

    python publish.py --dry     prints what it would publish, sends nothing
"""
from __future__ import annotations

import json
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "outlook_sync"))
from cyan_calendar import _session  # noqa: E402

STATE = Path.home() / ".cache" / "cyanmanager" / "bt_batteries.json"
OUTCOME = STATE.with_suffix(".outcome")     # the last run's outcome: "ok" or the failure
LOG = Path(__file__).with_name("bt_batteries.log")
TIMEOUT = 2.0                               # seconds CyanHouse gets before it counts as unreachable
VPN_SKIP = "on the Cisco VPN: not sent"


def connected_devices() -> dict[str, int]:
    """{device name: percent}: on Windows the Bluetooth devices' charge (windows_bt.py),
    on Linux every UPower device with a battery of its own."""
    if sys.platform == "win32":
        import logitech_hidpp
        import poly_bt700
        import windows_bt
        found = windows_bt.connected_devices()
        for extra in (poly_bt700, logitech_hidpp):  # the headset and the mouse behind USB adapters
            try:
                found.update(extra.connected_devices())
            except Exception as e:                  # one adapter failing does not stop the rest
                print(f"{extra.__name__}: {type(e).__name__}: {e}", file=sys.stderr)
        return found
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
        if info.get("native-path", "").startswith("hidpp_battery"):
            continue            # the Logitech ones are read from the kernel below
        name = info.get("model") or info.get("native-path", "")
        try:
            found[name] = round(float(info["percentage"].rstrip("%").replace(",", ".")))
        except ValueError:
            continue
    found.update(logitech_kernel())
    try:                      # the AULA keyboard behind its 2.4G dongle, which UPower misses
        import aula_f99
        found.update(aula_f99.connected_devices())
    except Exception as e:
        print(f"aula_f99: {type(e).__name__}: {e}", file=sys.stderr)
    return found


def logitech_kernel() -> dict[str, int]:
    """{"Logitech <model>": percent} from the kernel's hidpp_battery_* (Linux), not UPower's:
    a mouse plugged in by cable has a second entry (same serial) next to its receiver's, and
    UPower then drops both; it also names one first by the bare model ("G502 X PLUS"). The
    entry with status Unknown is the path the mouse is not on right now: skipped."""
    found: dict[str, int] = {}
    for d in sorted(Path("/sys/class/power_supply").glob("hidpp_battery_*")):
        try:
            if (d / "status").read_text().strip() == "Unknown":
                continue
            model = (d / "model_name").read_text().strip()
            found[f"Logitech {model}"] = int((d / "capacity").read_text())
        except (OSError, ValueError):
            continue
    return found


def main(dry: bool) -> str | None:
    """Publishes; returns VPN_SKIP when it sent nothing for being on the VPN, else None."""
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
        if vpn_up():
            return VPN_SKIP          # not a failure: the charges wait for the next run off the VPN
        session, base = _session()
        why = unreachable(base)
        if why:
            raise SystemExit(why)
        import requests
        for body in send:
            try:
                r = session.post(f"{base}/api/batteries", json=body, timeout=TIMEOUT)
            except requests.exceptions.SSLError:
                # on the work VPN its proxy answers in CyanHouse's place with a certificate of
                # its own: refused before anything (sign-in included) is sent through it
                raise SystemExit("CyanHouse not reached: TLS intercepted (work VPN)")
            except requests.RequestException as e:
                raise SystemExit(f"CyanHouse not reached in {TIMEOUT:g} s: {type(e).__name__}")
            if r.status_code >= 400:
                raise SystemExit(f"{body['name']}: HTTP {r.status_code} {r.text[:200]}")
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(now), encoding="utf-8")


def vpn_up() -> bool:
    """Whether the Cisco VPN is connected (Windows): its adapter ("Cisco AnyConnect Virtual
    Miniport Adapter") is Up. Its HTTPS proxy stands in for CyanHouse there, so nothing is
    sent at all, not even the sign-in. As in outlook_sync/trigger.py."""
    if sys.platform != "win32":
        return False
    r = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command",
         "@(Get-NetAdapter -InterfaceDescription '*AnyConnect*' -IncludeHidden -ErrorAction SilentlyContinue"
         " | Where-Object Status -eq 'Up').Count"],
        capture_output=True, text=True, timeout=10, creationflags=subprocess.CREATE_NO_WINDOW)
    if r.returncode != 0 or not r.stdout.strip().isdigit():
        raise RuntimeError(f"could not read the network adapters: {r.stderr.strip() or r.stdout.strip()}")
    return int(r.stdout.strip()) > 0


def unreachable(base: str) -> str:
    """Why CyanHouse cannot be reached within TIMEOUT seconds, name lookup included; "" if it can.
    The lookup has no timeout of its own, so the attempt runs in a thread that is given up on."""
    parts = urlsplit(base)
    host, port = parts.hostname or "", parts.port or (443 if parts.scheme == "https" else 80)
    result: list[str] = []

    def attempt() -> None:
        try:
            socket.create_connection((host, port), timeout=TIMEOUT).close()
            result.append("")
        except OSError as e:
            result.append(f"CyanHouse unreachable ({host}:{port}): {e}")

    t = threading.Thread(target=attempt, daemon=True)
    t.start()
    t.join(TIMEOUT)
    return result[0] if result else f"CyanHouse unreachable ({host}:{port}): no answer in {TIMEOUT:g} s"


def log_outcome(outcome: str) -> None:
    """Note the run's outcome in LOG when it is not the last run's."""
    try:
        last = OUTCOME.read_text(encoding="utf-8")
    except OSError:
        last = "ok"
    if outcome == last:
        return
    line = "published again" if outcome == "ok" else outcome
    with LOG.open("a", encoding="utf-8") as f:
        f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {line}\n")
    OUTCOME.parent.mkdir(parents=True, exist_ok=True)
    OUTCOME.write_text(outcome, encoding="utf-8")


if __name__ == "__main__":
    dry = "--dry" in sys.argv[1:]
    try:
        outcome = main(dry)
    except SystemExit as e:
        if e.code in (None, 0):
            raise
        if not dry:
            log_outcome(str(e.code))
        raise
    except Exception as e:      # noqa: BLE001 - logged, then the run fails
        if not dry:
            log_outcome(f"{type(e).__name__}: {e}")
        raise
    else:
        if not dry:
            log_outcome(outcome or "ok")
