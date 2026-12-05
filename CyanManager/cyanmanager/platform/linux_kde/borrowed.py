"""What CyanManager borrows from the user's KDE settings while it runs (Plasma's volume
symbol, its volume keys), with what they were, so it is given back: on stop, or on the
next run after a crash. Kept in a file, as a crash leaves nothing else.
"""
from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

from cyanmanager.paths import config_dir


class Borrowed:
    def __init__(self, path: Path | None = None):
        self.path = path or config_dir() / ".kde-borrowed.json"
        self._lock = threading.Lock()

    def _read(self) -> dict[str, Any]:
        try:
            return json.loads(self.path.read_text())
        except (OSError, ValueError):
            return {}

    def _write(self, d: dict[str, Any]) -> None:
        if d:
            self.path.write_text(json.dumps(d, indent=1))
        else:
            self.path.unlink(missing_ok=True)

    def keep(self, key: str, original: Any) -> None:
        """Remember what `key` was before we change it (the first time only: a value left
        by a crashed run is the user's, not ours)."""
        with self._lock:
            d = self._read()
            if key not in d:
                d[key] = original
                self._write(d)

    def get(self, key: str, default: Any = None) -> Any:
        with self._lock:
            return self._read().get(key, default)

    def give_back(self, key: str) -> None:
        with self._lock:
            d = self._read()
            d.pop(key, None)
            self._write(d)

    def keys(self, prefix: str = "") -> list[str]:
        with self._lock:
            return [k for k in self._read() if k.startswith(prefix)]
