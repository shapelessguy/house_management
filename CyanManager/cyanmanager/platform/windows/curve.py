"""The old CyanManager's table (get_relative_volume), tried by ear on the speakers: at each level,
what made a sound as loud as at full volume. Not the volume's curve (that is Windows' own dB,
read off each output: volume.py), and nothing below 10%: kept as the record of where the old
alarm turned (the Desk service's default). Pure: imports anywhere."""
from __future__ import annotations

import math

KEPT = {1.0: 0.03, 0.9: 0.032, 0.8: 0.038, 0.7: 0.043, 0.6: 0.055, 0.5: 0.09,
        0.4: 0.14, 0.3: 0.21, 0.2: 0.45, 0.1: 1.0}


def decibels_at(level: float) -> float:
    """What the volume at `level` (0..1) takes off, in dB; -inf below the table."""
    keys = sorted(KEPT, reverse=True)
    for upper, lower in zip(keys, keys[1:]):
        if lower <= level <= upper:
            kept = KEPT[lower] + (level - lower) / (upper - lower) * (KEPT[upper] - KEPT[lower])
            return 20 * math.log10(KEPT[1.0] / kept)
    return float("-inf")
