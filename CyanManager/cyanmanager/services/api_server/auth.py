"""Who may call the API server: it runs things on this PC (typing, keys, the keyring's
password), so a caller signs in with its CyanHouse credentials, the same
`Authorization: Basic base64(user:token)` the phone sends to CyanHouse, and CyanHouse
forwards its caller's.

The users come from CyanHouse (GET /api/controls/users: each one's name, the SHA-256 of
their token -- this PC never holds anyone's token but its own -- and whether they have the
Controls panel), fetched as this instance (INSTANCE_ID / INSTANCE_TOKEN), retried in the
background until it works. Calls from this PC itself need no credentials. With no users
every other caller is refused: failing open would leave the PC to anyone on the network.
"""
from __future__ import annotations

import base64
import hashlib
import logging
import secrets
import threading
from typing import Callable

import requests

log = logging.getLogger(__name__)
LOOPBACK = {"127.0.0.1", "::1"}
RETRY = 30


class Users:
    def __init__(self, url: Callable[[], str], credentials: Callable[[], tuple[str, str]]):
        self._url, self._credentials = url, credentials
        self._users: dict = {}
        self._stop = threading.Event()

    def load(self) -> None:
        """Fetch them, retrying in the background until it works."""
        self._stop.clear()
        threading.Thread(target=self._fetch_until_done, name="api users", daemon=True).start()

    def close(self) -> None:
        self._stop.set()

    def _fetch_until_done(self) -> None:
        while not self._stop.is_set():
            try:
                url, creds = self._url(), self._credentials()
                if not url or not all(creds):
                    raise RuntimeError("set CYANHOUSE_URL, INSTANCE_ID and INSTANCE_TOKEN in .env")
                r = requests.get(f"{url}/api/controls/users", auth=creds, timeout=10)
                r.raise_for_status()
                self._users = r.json()
                log.info("API server: %s users from CyanHouse", len(self._users))
                return
            except Exception as e:
                log.warning("API server: cannot fetch the users from CyanHouse, again in %ss: %s", RETRY, e)
            self._stop.wait(RETRY)

    def user(self, authorization: str | None) -> dict | None:
        if not authorization or authorization[:6].lower() != "basic ":
            return None
        try:
            name, _, token = base64.b64decode(authorization[6:].strip()).decode("utf-8").partition(":")
        except Exception:
            return None
        user = self._users.get(name)
        expected = (user or {}).get("token_sha256")
        if not expected or not secrets.compare_digest(expected, hashlib.sha256(token.encode()).hexdigest()):
            return None
        return user

    def allowed(self, remote: str | None, authorization: str | None, controls: bool = True) -> bool:
        """controls: the route drives the PC, so only a user with the Controls panel."""
        if remote in LOOPBACK:
            return True
        user = self.user(authorization)
        if user is None:
            return False
        return not controls or bool(user.get("controls"))
