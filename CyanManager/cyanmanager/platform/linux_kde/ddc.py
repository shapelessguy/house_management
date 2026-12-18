"""Single screens on and off through the monitor itself: DDC/CI's power mode (VCP D6), with
ddcutil -- as windows/ddc.py does through dxva2. KWin can only
put every screen in standby at once (its DPMS ignores which output is asked for).

A monitor is found by its connector (DP-2...) when ddcutil names a different one for each,
else by its model in the screen's name: the NVIDIA driver does not say which I2C bus is
which connector, and two identical monitors cannot be told apart, nor need to be when both
are switched. A monitor waking up drops the DDC answer: "on" is checked and sent again.
"""
from __future__ import annotations

import logging
import re
import shutil
import subprocess
import threading
import time

from ..common import ddc_inputs

log = logging.getLogger(__name__)
ON, OFF = "01", "04"            # D6: 1 on, 4 off (DPM off)
# each call straight to the setting: no DDC check of the monitor, no MCCS version probe (both
# retried for seconds by some monitors, so the screens went off seconds apart), short waits
FAST = ("--skip-ddc-checks", "--mccs", "2.1", "--sleep-multiplier", ".3")

_lock = threading.Lock()
_displays: list[dict] | None = None   # ddcutil detect, kept in memory: it takes seconds


def available() -> bool:
    return shutil.which("ddcutil") is not None


def _ddcutil(*args: str, timeout: float = 20) -> subprocess.CompletedProcess:
    return subprocess.run(["ddcutil", *args], capture_output=True, text=True, timeout=timeout, check=False)


def displays(refresh: bool = False) -> list[dict]:
    """[{"bus": 19, "connector": "DP-2", "model": "24N1A", "monitor": "HKC:24N1A:..."}] that answer:
    found the first time (CyanManager's start), then kept."""
    global _displays
    with _lock:
        if _displays is None or refresh:
            out = _ddcutil("detect", "--brief", timeout=60).stdout
            found = []
            for block in re.split(r"\n(?=\S)", out):
                if not block.startswith("Display"):
                    continue                       # "Invalid display": no DDC (a TV)
                bus = re.search(r"/dev/i2c-(\d+)", block)
                conn = re.search(r"DRM connector:\s+card\d+-(\S+)", block)
                mon = re.search(r"Monitor:\s+(\S+)", block)
                if bus and mon:
                    parts = mon.group(1).split(":")
                    found.append({"bus": int(bus.group(1)), "connector": conn.group(1) if conn else "",
                                  "model": parts[1] if len(parts) > 1 else "", "monitor": mon.group(1)})
            _displays = found
        return list(_displays)


def buses(screens: list[dict]) -> list[int]:
    """The I2C buses of these screens ({"connector", "name"}), those that have one."""
    found, used = displays(), set()
    unique = {c for c in (d["connector"] for d in found) if c and sum(x["connector"] == c for x in found) == 1}
    out = []
    for s in screens:
        hit = next((d for d in found if d["bus"] not in used and d["connector"] in unique
                    and d["connector"] == s["connector"]), None)
        if hit is None:
            hit = next((d for d in found if d["bus"] not in used and d["model"]
                        and d["model"].casefold() in s["name"].casefold()), None)
        if hit is None:
            log.info("screen %s (%s): no DDC/CI", s["connector"], s["name"])
            continue
        used.add(hit["bus"])
        out.append(hit["bus"])
    return out


def _mode(bus: int) -> str | None:
    m = re.search(r"sl=0x([0-9a-fA-F]{2})", _ddcutil("--bus", str(bus), *FAST, "getvcp", "D6", timeout=5).stdout)
    return m.group(1) if m else None


def _send(bus: int, want: str) -> None:
    _ddcutil("--bus", str(bus), *FAST, "--noverify", "setvcp", "D6", want, timeout=5)


def _parallel(fn, buses_: list[int]) -> None:
    threads = [threading.Thread(target=fn, args=(b,), daemon=True) for b in buses_]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)


def set_power(screens: list[dict], on: bool) -> None:
    """These screens on or off together, the command to every one at the same moment.
    Off: sent once and left alone -- a monitor in standby does not answer, and every question
    on its connection makes the other screens flicker. On: each checked and sent again only if
    it did not take (a monitor waking drops the answer)."""
    want = ON if on else OFF
    pending = buses(screens)
    if not on:
        _parallel(lambda b: _send(b, want), pending)
        return
    for _ in range(4):
        if not pending:
            return
        _parallel(lambda b: _send(b, want), pending)
        time.sleep(1.0)
        modes: dict[int, str | None] = {}
        _parallel(lambda b: modes.__setitem__(b, _mode(b)), pending)
        pending = [b for b in pending if modes.get(b) != want]
    for b in pending:
        log.warning("DDC: the monitor on bus %s did not turn %s", b, "on" if on else "off")


# ------------------------------------------------------------ inputs (VCP 60)

_listed: dict[int, list[int]] = {}    # each bus's inputs from its capabilities: asked once


def _natural(text: str) -> list:
    return [int(p) if p.isdigit() else p for p in re.split(r"(\d+)", text)]


def screen_buses(screens: list[dict]) -> dict[str, int]:
    """{connector: bus} for these screens ({"connector", "name"}): by the connector where ddcutil
    names a different one for each, else by model, identical monitors paired in order (the
    lowest bus with the first connector: the NVIDIA driver numbers them so)."""
    found = displays()
    unique = {c for c in (d["connector"] for d in found) if c and sum(x["connector"] == c for x in found) == 1}
    out: dict[str, int] = {}
    for s in screens:
        hit = next((d for d in found if d["connector"] in unique and d["connector"] == s["connector"]), None)
        if hit:
            out[s["connector"]] = hit["bus"]
    left = [d for d in found if d["bus"] not in out.values()]
    for model in {d["model"] for d in left if d["model"]}:
        buses_ = sorted(d["bus"] for d in left if d["model"] == model)
        same = sorted((s["connector"] for s in screens if s["connector"] not in out
                       and model.casefold() in s["name"].casefold()), key=_natural)
        out.update(zip(same, buses_))
    return out


def _inputs_listed(bus: int) -> list[int]:
    if bus not in _listed:
        out = _ddcutil("--bus", str(bus), "--skip-ddc-checks", "capabilities", "--verbose", timeout=20).stdout
        m = re.search(r"Unparsed capabilities string:\s*(.*)", out)
        _listed[bus] = ddc_inputs.from_capabilities(m.group(1)) if m else []
    return _listed[bus]


def inputs(screens: list[dict]) -> dict[str, dict]:
    """{connector: {"current": 3 or None, "choices": [{"value", "name"}]}} for those that answer."""
    by_conn = screen_buses(screens)
    out: dict[str, dict] = {}

    def ask(conn: str) -> None:
        bus = by_conn[conn]
        m = re.search(r"sl=0x([0-9a-fA-F]{2})", _ddcutil("--bus", str(bus), *FAST, "getvcp", "60", timeout=5).stdout)
        if m:
            current = int(m.group(1), 16)
            out[conn] = {"current": current, "choices": ddc_inputs.choices(_inputs_listed(bus), current)}
    _parallel(ask, list(by_conn))
    return out


def set_input(screens: list[dict], connector: str, value: int) -> None:
    """The screen on this connector to this input; screens: every one connected (identical
    monitors are told apart by their order)."""
    bus = screen_buses(screens).get(connector)
    if bus is None:
        raise RuntimeError(f"the screen on {connector} does not answer DDC/CI")
    r = _ddcutil("--bus", str(bus), *FAST, "--noverify", "setvcp", "60", f"0x{value:02x}", timeout=5)
    if r.returncode:
        raise RuntimeError(f"{connector}: {(r.stderr or r.stdout).strip() or 'ddcutil failed'}")
