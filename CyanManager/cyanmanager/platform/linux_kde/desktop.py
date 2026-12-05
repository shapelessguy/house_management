"""Screens, windows and virtual desktops on KDE Plasma (Wayland or X11), through KWin."""
from __future__ import annotations

import json
import subprocess
import time

from cyanmanager.core.models import DesktopState, Display, Rect, VirtualDesktop, WindowInfo, WindowState
from ..common.displays import display_id
from .kwin import KWinBridge

SET_WINDOW_JS = r"""
const w = workspace.windowList().find(x => String(x.internalId) === ARGS.id);
if (!w) { __report({__error: "no window " + ARGS.id}); return; }
if (ARGS.state !== "minimized" && w.minimized) w.minimized = false;
if (ARGS.rect || ARGS.state === "normal" || ARGS.state === "maximized") {
  if (w.fullScreen) w.fullScreen = false;
  w.setMaximize(false, false);
}
if (ARGS.desktops !== null) {
  if (ARGS.desktops.length === 0) w.onAllDesktops = true;
  else w.desktops = workspace.desktops.filter(d => ARGS.desktops.includes(String(d.id)));
}
if (ARGS.on_top !== null) w.keepAbove = ARGS.on_top;
if (ARGS.rect) w.frameGeometry = {x: ARGS.rect.x, y: ARGS.rect.y, width: ARGS.rect.width, height: ARGS.rect.height};
if (ARGS.state === "maximized") w.setMaximize(true, true);
if (ARGS.state === "fullscreen") w.fullScreen = true;
if (ARGS.state === "minimized") w.minimized = true;
else if (ARGS.activate && (w.onAllDesktops || w.desktops.includes(workspace.currentDesktop))) workspace.activeWindow = w;
const g = w.frameGeometry;
__report({x: g.x, y: g.y, width: g.width, height: g.height, output: w.output ? w.output.name : null});
"""

CLOSE_WINDOW_JS = r"""
const w = workspace.windowList().find(x => String(x.internalId) === ARGS.id);
if (!w) { __report({__error: "no window " + ARGS.id}); return; }
w.closeWindow();
__report({ok: true});
"""

SWITCH_DESKTOP_JS = r"""
const d = workspace.desktops.find(x => String(x.id) === ARGS.id);
if (!d) { __report({__error: "no desktop " + ARGS.id}); return; }
workspace.currentDesktop = d;
__report({ok: true});
"""

CREATE_DESKTOP_JS = r"""
workspace.createDesktop(workspace.desktops.length, ARGS.name);
__report({id: String(workspace.desktops[workspace.desktops.length - 1].id)});
"""

SNAPSHOT_JS = r"""
const screens = workspace.screens.map(s => ({
  name: s.name, manufacturer: s.manufacturer || "", model: s.model || "", serial: s.serialNumber || "",
  x: s.geometry.x, y: s.geometry.y, width: s.geometry.width, height: s.geometry.height,
  scale: s.devicePixelRatio,
  work: (() => { const a = workspace.clientArea(KWin.MaximizeArea, s, workspace.currentDesktop);
                 return {x: a.x, y: a.y, width: a.width, height: a.height}; })(),
}));
const windows = [];
for (const w of workspace.windowList()) {
  if (!w.normalWindow) continue;  // panels, desktop, popups, notifications
  const g = w.frameGeometry;
  windows.push({
    id: String(w.internalId), title: w.caption || "", app_id: w.desktopFileName || w.resourceClass || "",
    pid: w.pid, x: g.x, y: g.y, width: g.width, height: g.height,
    output: w.output ? w.output.name : null, minimized: w.minimized, fullscreen: w.fullScreen,
    maximized: w.maximizeMode === 3, skip_taskbar: w.skipTaskbar, active: w.active, on_top: w.keepAbove,
    desktops: w.onAllDesktops ? [] : w.desktops.map(d => String(d.id)),
  });
}
__report({
  screens: screens, windows: windows,
  desktops: workspace.desktops.map((d, i) => ({id: String(d.id), number: i + 1, name: d.name})),
  current: String(workspace.currentDesktop.id),
});
"""


class KdeDesktop:
    PRIMARY_TTL = 5.0

    def __init__(self, bridge: KWinBridge | None = None):
        self.bridge = bridge or KWinBridge()
        self._primary: str | None = None
        self._primary_at = 0.0

    def _primary_connector(self) -> str | None:
        """KWin's scripts do not say which screen is primary: kscreen does (priority 1)."""
        if time.monotonic() - self._primary_at > self.PRIMARY_TTL:
            self._primary_at = time.monotonic()
            try:
                out = subprocess.run(["kscreen-doctor", "-j"], capture_output=True, text=True, timeout=3).stdout
                outputs = json.loads(out).get("outputs", [])
                self._primary = next((o["name"] for o in outputs if o.get("priority") == 1), None)
            except (OSError, ValueError, subprocess.TimeoutExpired):
                self._primary = None
        return self._primary

    def snapshot(self) -> DesktopState:
        data = self.bridge.run(SNAPSHOT_JS)
        primary = self._primary_connector()
        displays = []
        for s in data["screens"]:
            d = Display(
                id=display_id(s["manufacturer"], s["model"], s["serial"], s["name"]),
                connector=s["name"],
                name=" ".join(p for p in (s["manufacturer"], s["model"]) if p) or s["name"],
                rect=Rect(round(s["x"]), round(s["y"]), round(s["width"]), round(s["height"])),
                scale=float(s["scale"]),
                primary=s["name"] == primary,
                work_area=Rect(round(s["work"]["x"]), round(s["work"]["y"]),
                               round(s["work"]["width"]), round(s["work"]["height"])) if s.get("work") else None,
            )
            displays.append(d)

        windows = []
        for w in data["windows"]:
            if w["minimized"]:
                state = WindowState.MINIMIZED
            elif w["fullscreen"]:
                state = WindowState.FULLSCREEN
            elif w["maximized"]:
                state = WindowState.MAXIMIZED
            else:
                state = WindowState.NORMAL
            windows.append(WindowInfo(
                id=w["id"], title=w["title"], app_id=w["app_id"], pid=int(w["pid"] or 0),
                rect=Rect(round(w["x"]), round(w["y"]), round(w["width"]), round(w["height"])),
                connector=w["output"], state=state,
                in_taskbar=not w["skip_taskbar"], active=bool(w["active"]),
                desktop_ids=tuple(w["desktops"]), on_top=bool(w.get("on_top")),
            ))
        desktops = tuple(VirtualDesktop(d["id"], int(d["number"]), d["name"]) for d in data["desktops"])
        return DesktopState(tuple(displays), tuple(windows), desktops, data["current"])

    def set_window(self, window_id: str, rect: Rect | None, state: WindowState | None,
                   activate: bool = False, desktop_ids=None, on_top: bool | None = None) -> None:
        self._run(SET_WINDOW_JS, id=window_id, rect=rect.to_dict() if rect else None,
                  state=str(state) if state else None, activate=activate,
                  desktops=list(desktop_ids) if desktop_ids is not None else None, on_top=on_top)

    def switch_desktop(self, desktop_id: str) -> None:
        self._run(SWITCH_DESKTOP_JS, id=desktop_id)

    def close_window(self, window_id: str) -> None:
        self._run(CLOSE_WINDOW_JS, id=window_id)

    def create_desktop(self, name: str) -> str:
        return self._run(CREATE_DESKTOP_JS, name=name)["id"]

    def set_display_order(self, connectors) -> None:
        """kscreen's priorities: 1 is the primary screen, then 2, 3..."""
        out = subprocess.run(["kscreen-doctor", "-j"], capture_output=True, text=True, timeout=5, check=True).stdout
        outputs = [o for o in json.loads(out).get("outputs", []) if o.get("enabled") and o.get("connected")]
        rest = sorted((o for o in outputs if o["name"] not in connectors), key=lambda o: o.get("priority") or 99)
        order = [c for c in connectors if any(o["name"] == c for o in outputs)] + [o["name"] for o in rest]
        subprocess.run(["kscreen-doctor", *(f"output.{n}.priority.{i}" for i, n in enumerate(order, 1))],
                       capture_output=True, text=True, timeout=10, check=True)
        self._primary_at = 0.0

    def _run(self, js: str, **args):
        return self.bridge.run(f"const ARGS = {json.dumps(args)};\n{js}")

    def displays(self) -> list[Display]:
        return list(self.snapshot().displays)

    def windows(self) -> list[WindowInfo]:
        return list(self.snapshot().windows)
