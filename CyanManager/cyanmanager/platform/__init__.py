"""Picks the backend for this machine. The only place that looks at the OS.

CYANMANAGER_PLATFORM=fake (or linux_kde, windows) forces one.
"""
from __future__ import annotations

import os
import sys

from cyanmanager.core.ports import Platform


def detect() -> str:
    forced = os.environ.get("CYANMANAGER_PLATFORM", "").strip()
    if forced:
        return forced
    if sys.platform.startswith("linux"):
        desktop = os.environ.get("XDG_CURRENT_DESKTOP", "").upper()
        if "KDE" in desktop:
            return "linux_kde"
        raise RuntimeError(f"no backend for this Linux desktop ({desktop or 'unknown'}): only KDE Plasma for now")
    if sys.platform == "win32":
        return "windows"
    raise RuntimeError(f"no backend for {sys.platform}")


def load_platform(name: str | None = None) -> Platform:
    name = name or detect()
    if name == "fake":
        from .fake import create
    elif name == "linux_kde":
        from .linux_kde import create
    elif name == "windows":
        from .windows import create
    else:
        raise ValueError(f"unknown platform {name!r}")
    return create()


def media():
    """This machine's media players module (players(), command()): MPRIS on KDE, the media
    sessions on Windows. ImportError where there is none (fake, or its library missing)."""
    name = detect()
    if name == "linux_kde":
        from .linux_kde import media as m
    elif name == "windows":
        from .windows import media as m
    else:
        raise ImportError(f"no media players on {name!r}")
    return m
