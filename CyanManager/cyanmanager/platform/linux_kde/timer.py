"""The Timer on KDE: common/timer's program, an X11 window (so it can take the focus), put right
below the pointer by KWin -- on Wayland only KWin knows where the pointer is in the screens'
coordinates; X11's idea of it is off while it is over a Wayland window, and scaled."""
from __future__ import annotations

import json
import time

from ..common.timer import GAP, TimerProcess

PLACE_JS = r"""
const w = workspace.windowList().find(x => x.pid === ARGS.pid && x.caption === ARGS.title);
if (!w) { __report({found: false}); return; }
const c = workspace.cursorPos;
const a = workspace.clientArea(KWin.PlacementArea, workspace.screenAt(c), workspace.currentDesktop);
const g = w.frameGeometry;
const x = Math.max(a.x, Math.min(Math.round(c.x - g.width / 2), a.x + a.width - g.width));
const y = Math.max(a.y, Math.min(Math.round(c.y + ARGS.gap), a.y + a.height - g.height));
w.frameGeometry = {x: x, y: y, width: g.width, height: g.height};
__report({found: true, x: x, y: y});
"""


def kde_timer(bridge) -> TimerProcess:
    def place(pid: int, title: str) -> None:
        args = json.dumps({"pid": pid, "title": title, "gap": GAP})
        end = time.monotonic() + 2
        while True:                      # it reaches KWin a moment after it is shown
            if bridge.run(f"const ARGS = {args};\n{PLACE_JS}", timeout=2)["found"]:
                return
            if time.monotonic() > end:
                raise RuntimeError(f"KWin has no window {title!r}")
            time.sleep(0.03)
    return TimerProcess(env={"QT_QPA_PLATFORM": "xcb"}, place=place)
