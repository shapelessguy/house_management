"""Windows' pixels and the profile's. Pure.

This process is per-monitor DPI aware, so Windows hands it physical pixels. A profile is
in logical pixels (what KDE uses, and what a 150% screen's layout means on any OS): each
screen keeps its physical top-left corner, and what is inside it is divided by its scale.
A scaled screen thus looks smaller than the space it takes; rectangles relative to a
screen -- all a layout stores -- are the same on both OSes.
"""
from __future__ import annotations

from dataclasses import dataclass

from cyanmanager.core.models import Rect


@dataclass(frozen=True)
class Screen:
    physical: Rect      # where Windows has it
    scale: float        # its DPI / 96

    @property
    def logical(self) -> Rect:
        p = self.physical
        return Rect(p.x, p.y, round(p.width / self.scale), round(p.height / self.scale))

    def to_logical(self, r: Rect) -> Rect:
        p, s = self.physical, self.scale
        return Rect(round(p.x + (r.x - p.x) / s), round(p.y + (r.y - p.y) / s), round(r.width / s), round(r.height / s))

    def to_physical(self, r: Rect) -> Rect:
        p, s = self.physical, self.scale
        return Rect(round(p.x + (r.x - p.x) * s), round(p.y + (r.y - p.y) * s), round(r.width * s), round(r.height * s))


def screen_at(screens: list[Screen], r: Rect, logical: bool = True) -> Screen | None:
    """The screen under the rectangle's centre, else the nearest."""
    if not screens:
        return None
    cx, cy = r.center

    def dist(s: Screen) -> float:
        a = s.logical if logical else s.physical
        dx = max(a.x - cx, 0, cx - (a.x + a.width))
        dy = max(a.y - cy, 0, cy - (a.y + a.height))
        return dx * dx + dy * dy
    return min(screens, key=dist)
