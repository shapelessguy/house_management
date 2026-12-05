"""Display identity and which display each window is on. Pure functions.

A display's id comes from what the monitor says it is (maker, model, serial).
Two identical monitors may say exactly the same thing (cheap panels report a
serial of 0000000000001), so ids that collide are numbered left to right,
then top to bottom: the same on any port and on any OS, as long as the screens
stay arranged the same way.
"""
from __future__ import annotations

from dataclasses import replace

from .models import Display, WindowInfo


def _order(d: Display) -> tuple[int, int]:
    return d.rect.x, d.rect.y


def unique_ids(displays: list[Display]) -> list[Display]:
    """Sorted left to right; ids made unique by a -1, -2... suffix where they collide."""
    ordered = sorted(displays, key=_order)
    counts: dict[str, int] = {}
    for d in ordered:
        counts[d.id] = counts.get(d.id, 0) + 1
    seen: dict[str, int] = {}
    out = []
    for d in ordered:
        if counts[d.id] > 1:
            seen[d.id] = seen.get(d.id, 0) + 1
            d = replace(d, id=f"{d.id}-{seen[d.id]}")
        out.append(d)
    return out


def _key(s: str) -> str:
    return "".join(c for c in s.casefold() if c.isalnum())


def find_display(name: str, displays: list[Display]) -> Display | None:
    """The screen `name` means: its id, connector or name, whole or in part."""
    key = _key(name)
    if not key:
        return None
    for exact in (True, False):
        for d in displays:
            for v in (d.id, d.connector, d.name):
                k = _key(v)
                if k == key if exact else key in k:
                    return d
    return None


def display_order(names: list[str], displays: list[Display]) -> list[Display]:
    """The screens these names mean, in their order, those not connected now left out."""
    out: list[Display] = []
    for n in names:
        d = find_display(n, displays)
        if d is not None and d not in out:
            out.append(d)
    return out


def display_of(win: WindowInfo, displays: list[Display]) -> Display | None:
    """The display the OS says the window is on, else the one under its centre."""
    if win.connector:
        for d in displays:
            if d.connector == win.connector:
                return d
    cx, cy = win.rect.center
    for d in displays:
        if d.rect.contains(cx, cy):
            return d
    return None


def place_windows(windows: list[WindowInfo], displays: list[Display]) -> list[WindowInfo]:
    out = []
    for w in windows:
        d = display_of(w, displays)
        out.append(replace(w, display_id=d.id if d else None))
    return out
