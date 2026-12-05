"""Where CyanManager keeps its files: in its own folder, as it always did.

  <project>/configurations/<profile>.json   the profiles
  <project>/profile.txt                     the profile in use on this PC

CYANMANAGER_CONFIG points it at another folder (tests, a second instance).
"""
from __future__ import annotations

import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def config_dir() -> Path:
    env = os.environ.get("CYANMANAGER_CONFIG")
    return Path(env) if env else PROJECT_ROOT
