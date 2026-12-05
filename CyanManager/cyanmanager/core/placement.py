"""Where a window goes on a display. Pure functions: the backend only executes the result.

Modes:
  keep      same place and size relative to the display (scaled to the new one)
  maximize  maximized on that display
  left / right / top / bottom   half of the display's work area
  center    centred, its size kept (shrunk to fit)
"""
from __future__ import annotations

from dataclasses import dataclass

from .models import Display, Rect, WindowState

MODES = ("keep", "maximize", "left", "right", "top", "bottom", "center")


@dataclass(frozen=True)
class Placement:
    rect: Rect | None          # None: leave geometry alone
    state: WindowState


def area(d: Display) -> Rect:
    """Where windows may go: the screen without panels, when the OS says."""
    return d.work_area or d.rect


def clamp(r: Rect, a: Rect) -> Rect:
    w, h = min(r.width, a.width), min(r.height, a.height)
    x = min(max(r.x, a.x), a.x + a.width - w)
    y = min(max(r.y, a.y), a.y + a.height - h)
    return Rect(x, y, w, h)


def place(win_rect: Rect, src: Display | None, dst: Display, mode: str) -> Placement:
    a = area(dst)
    if mode == "maximize":
        return Placement(clamp(win_rect, a) if src is None or src.id != dst.id else None, WindowState.MAXIMIZED)
    if mode == "left":
        return Placement(Rect(a.x, a.y, a.width // 2, a.height), WindowState.NORMAL)
    if mode == "right":
        return Placement(Rect(a.x + a.width - a.width // 2, a.y, a.width // 2, a.height), WindowState.NORMAL)
    if mode == "top":
        return Placement(Rect(a.x, a.y, a.width, a.height // 2), WindowState.NORMAL)
    if mode == "bottom":
        return Placement(Rect(a.x, a.y + a.height - a.height // 2, a.width, a.height // 2), WindowState.NORMAL)
    if mode == "center":
        w, h = min(win_rect.width, a.width), min(win_rect.height, a.height)
        return Placement(Rect(a.x + (a.width - w) // 2, a.y + (a.height - h) // 2, w, h), WindowState.NORMAL)
    if mode == "keep":
        if src is None:
            return place(win_rect, src, dst, "center")
        sa = area(src)
        fx, fy = a.width / sa.width, a.height / sa.height
        r = Rect(a.x + round((win_rect.x - sa.x) * fx), a.y + round((win_rect.y - sa.y) * fy),
                 round(win_rect.width * fx), round(win_rect.height * fy))
        return Placement(clamp(r, a), WindowState.NORMAL)
    raise ValueError(f"unknown placement mode {mode!r} (one of {', '.join(MODES)})")
