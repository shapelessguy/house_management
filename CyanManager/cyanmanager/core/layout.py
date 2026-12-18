"""The saved layout: each application's desktop, display, rectangle and state.
Each OS has a default layout, and may have one of its own per monitor profile.

capture() reads it from a running window, plan() works out what "Apply layout"
must do. Pure functions: the manager runs the plan through the platform.
"""
from __future__ import annotations

from dataclasses import dataclass

from .models import AppDefinition, AppPlacement, AppStatus, Display, Rect, Snapshot, WindowInfo, WindowState
from .placement import clamp


def layout_key(os_key: str, layout: str | None = None) -> str:
    """Where a layout's placements are kept in an application: the OS's own key for the
    default layout, "<os>@<monitor profile>" for that monitor profile's."""
    return f"{os_key}@{layout}" if layout else os_key


def desktop_numbers(win: WindowInfo, snap: Snapshot) -> tuple[int, ...]:
    """The numbers of the virtual desktops the window is on; empty: on all of them."""
    return tuple(sorted(d.number for d in snap.desktops if d.id in win.desktop_ids))


def capture(win: WindowInfo, snap: Snapshot, previous: AppPlacement | None = None) -> AppPlacement | None:
    display = next((d for d in snap.displays if d.id == win.display_id), None)
    if display is None:
        return None
    r = win.rect
    return AppPlacement(display_id=display.id, rect=Rect(r.x - display.rect.x, r.y - display.rect.y, r.width, r.height),
                        desktops=desktop_numbers(win, snap), state=win.state,
                        enabled=previous.enabled if previous else True, on_top=win.on_top)


def resolve(p: AppPlacement, displays: list[Display]) -> tuple[Display, Rect, bool] | None:
    """The display and absolute rectangle of a placement. The display not connected:
    the primary one (third value True), the rectangle kept inside it."""
    display = next((d for d in displays if d.id == p.display_id), None)
    fallback = display is None
    if fallback:
        display = next((d for d in displays if d.primary), displays[0] if displays else None)
        if display is None:
            return None
    r = Rect(display.rect.x + p.rect.x, display.rect.y + p.rect.y, p.rect.width, p.rect.height)
    return display, clamp(r, display.rect), fallback


def desktops_needed(apps: list[AppDefinition], os_key: str) -> int:
    placed = [p for p in (a.placement_on(os_key) for a in apps) if p and p.enabled]
    return max((n for p in placed for n in p.desktops), default=1)


@dataclass(frozen=True)
class Move:
    app: str
    window_id: str
    rect: Rect
    state: str
    desktops: tuple[int, ...]   # empty: every desktop
    display_id: str
    fallback: bool          # its display is not connected: put on the primary one
    on_top: bool = False


def plan(apps: list[AppDefinition], statuses: list[AppStatus], displays: list[Display],
         os_key: str) -> tuple[list[Move], list[tuple[str, str]]]:
    """Moves for the placed applications (on this OS: os_key) that have a window; (name, reason) for the others.
    A placement "closed": one move per window, each to be closed."""
    by_name = {s.name: s for s in statuses}
    moves, skipped = [], []
    for app in apps:
        p = app.placement_on(os_key)
        if p is None or not p.enabled:
            continue
        status = by_name.get(app.name)
        if status is None or not status.windows:
            skipped.append((app.name, "not running"))
            continue
        if p.state == WindowState.CLOSED:
            moves += [Move(app.name, w.id, w.rect, str(p.state), p.desktops, w.display_id or "", False, p.on_top)
                      for w in status.windows]
            continue
        target = resolve(p, displays)
        if target is None:
            skipped.append((app.name, "no display"))
            continue
        display, rect, fallback = target
        moves.append(Move(app.name, status.windows[0].id, rect, str(p.state), p.desktops, display.id, fallback, p.on_top))
    return moves, skipped
