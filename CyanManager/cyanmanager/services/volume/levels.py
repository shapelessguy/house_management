"""CyanManager's volume levels: 0 (mute) to N, each one a dB, the same on every OS.

The profile keeps them as dB, rising, one per level from 1:
    "volume": {"levels": [-50.0, -47.4, ..., 0.0]}
calibrated on the Devices page. A dB is what the volume takes off a sound (0: at its full); each
OS turns it into its own level through its curve (the backend's decibels_at), so a level is as
loud on Linux as on Windows. Pure: imports anywhere.
"""
from __future__ import annotations

import math
from typing import Callable

SECTION = "volume"
DEFAULT_COUNT = 20
DEFAULT_LOW = -50.0           # level 1, by default; the last level is 0 dB
FLOOR = -100.0                # no level below
MIN_COUNT, MAX_COUNT = 2, 100
NONE = float("-inf")


def evenly(count: int = DEFAULT_COUNT, low: float = DEFAULT_LOW, high: float = 0.0) -> list[float]:
    """`count` levels the same number of dB apart, from `low` to `high`."""
    return [round(low + (high - low) * i / (count - 1), 2) for i in range(count)]


def resample(dbs: list[float], count: int) -> list[float]:
    """The same curve with `count` levels: each new level at its place along the old ones."""
    if count == len(dbs):
        return list(dbs)
    out = []
    for i in range(count):
        x = i * (len(dbs) - 1) / (count - 1)
        lo = math.floor(x)
        hi = min(lo + 1, len(dbs) - 1)
        out.append(round(dbs[lo] + (x - lo) * (dbs[hi] - dbs[lo]), 2))
    return out


def check(dbs) -> list[float]:
    """The dB of each level, as the profile keeps them; ValueError if they cannot be."""
    if not isinstance(dbs, list) or not MIN_COUNT <= len(dbs) <= MAX_COUNT:
        raise ValueError(f"from {MIN_COUNT} to {MAX_COUNT} levels")
    try:
        out = [round(float(d), 2) for d in dbs]
    except (TypeError, ValueError):
        raise ValueError("a level's dB is a number") from None
    if any(math.isnan(d) or d < FLOOR or d > 0 for d in out):
        raise ValueError(f"a level's dB is from {FLOOR:g} to 0")
    if any(b <= a for a, b in zip(out, out[1:])):
        raise ValueError("each level is louder than the one below it")
    return out


def os_level(db: float, decibels_at: Callable[[float], float]) -> float:
    """The OS's level (0..1) that takes `db` off, on its curve (rising with the level)."""
    if db == NONE:
        return 0.0
    if db >= decibels_at(1.0):
        return 1.0
    lo, hi = 0.0, 1.0
    for _ in range(40):
        mid = (lo + hi) / 2
        if decibels_at(mid) < db:
            lo = mid
        else:
            hi = mid
    return hi


class Levels:
    def __init__(self, dbs: list[float]):
        self.dbs = list(dbs)

    @property
    def count(self) -> int:
        return len(self.dbs)

    def db(self, n: int) -> float:
        """Level n's dB (0: none)."""
        return NONE if n <= 0 else self.dbs[min(n, self.count) - 1]

    def nearest(self, db: float) -> int:
        """The level closest to `db` (0, mute, more than 6 dB below level 1)."""
        if db == NONE or math.isnan(db):
            return 0
        if db < self.dbs[0] - 6:          # far below level 1: as good as silent
            return 0
        return min(range(1, self.count + 1), key=lambda n: abs(self.dbs[n - 1] - db))

    def above(self, db: float) -> int:
        """The first level louder than `db` (the top one when none is)."""
        return next((n for n in range(1, self.count + 1) if self.dbs[n - 1] > db + 0.05), self.count)

    def below(self, db: float) -> int:
        """The last level quieter than `db` (0, mute, when none is)."""
        return next((n for n in range(self.count, 0, -1) if self.dbs[n - 1] < db - 0.05), 0)

    def of_fraction(self, x: float) -> int:
        """0..1 (the phone's slider, SET_VOLUME) -> the nearest level."""
        return round(min(max(float(x), 0.0), 1.0) * self.count)


class OsMap:
    """The map the volume runs on: level n (from 1) -> the OS's level (0..1), made from the levels'
    dB on this OS (the Devices page's button) and kept in the profile, by OS:
        "volume": {"levels": [...], "map": {"linux": {"levels": [the dB it was made from], "os": [...]}}}
    The OS's level now -> the level is read off it too: no dB while it runs."""

    def __init__(self, os: list[float]):
        self.os = list(os)

    @property
    def count(self) -> int:
        return len(self.os)

    def at(self, n: int) -> float:
        return 0.0 if n <= 0 else self.os[min(n, self.count) - 1]

    def nearest(self, level: float) -> int:
        """The level closest to the OS's `level` (0, mute, below half of level 1's)."""
        if level < self.os[0] / 2:
            return 0
        return min(range(1, self.count + 1), key=lambda n: abs(self.os[n - 1] - level))

    def above(self, level: float) -> int:
        return next((n for n in range(1, self.count + 1) if self.os[n - 1] > level + 1e-4), self.count)

    def below(self, level: float) -> int:
        return next((n for n in range(self.count, 0, -1) if self.os[n - 1] < level - 1e-4), 0)

    def of_fraction(self, x: float) -> int:
        """0..1 (the phone's slider, SET_VOLUME) -> the nearest level."""
        return round(min(max(float(x), 0.0), 1.0) * self.count)


def check_map(saved) -> tuple[list[float], list[float]]:
    """A map as the profile keeps it -> (the dB it was made from, the OS's levels); ValueError if it cannot be."""
    if not isinstance(saved, dict):
        raise ValueError("no map")
    dbs, os = check(saved.get("levels")), saved.get("os")
    if not isinstance(os, list) or len(os) != len(dbs):
        raise ValueError("a map has an OS level for each level")
    try:
        os = [float(x) for x in os]
    except (TypeError, ValueError):
        raise ValueError("an OS level is a number") from None
    if any(not 0 < x <= 1 for x in os) or any(b <= a for a, b in zip(os, os[1:])):
        raise ValueError("the OS's levels rise, from above 0 to 1")
    return dbs, os
