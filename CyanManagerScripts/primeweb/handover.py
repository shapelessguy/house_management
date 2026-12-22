"""Hands the password entered for the VPN to CyanManager, on this PC, for its TYPE_PASSWORD hotkey.

As soon as it is entered, whether or not the VPN then takes it. Both keep it in memory only, and
CyanManager never gives it back; it gets it again when it was restarted.
"""
from __future__ import annotations

import json
import threading
import urllib.request

URL = "http://127.0.0.1:8765/api/password"
LOOK_SECONDS = 15
_direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))      # never through a proxy


def _call(method: str, body: dict | None = None) -> dict:
    data = None if body is None else json.dumps(body).encode()
    r = urllib.request.Request(URL, data, {"Content-Type": "application/json"}, method=method)
    with _direct.open(r, timeout=5) as answer:
        return json.load(answer)


class Handover:
    def __init__(self):
        self._entered: str | None = None
        self._given: str | None = None
        self._wake = threading.Event()

    def give(self, password: str) -> None:
        """Returns at once: run() sends it."""
        self._entered = password
        self._wake.set()

    def sync(self) -> None:
        """CyanManager not running (or an older one) is no error: the next look tries again."""
        now = self._entered
        if now is None:
            return
        try:
            if now != self._given or not _call("GET")["set"]:
                _call("PUT", {"password": now})
            self._given = now
        except (OSError, ValueError, KeyError):
            pass

    def run(self) -> None:
        while True:
            self._wake.clear()
            self.sync()
            self._wake.wait(LOOK_SECONDS)
