"""Earth sync's "keep on phone" choices (android_wrapper, Sync.kt).

The phone app keeps a folder the same as the user's own Documents folder
(their WebDAV drive, EARTH.md) -- but only the folders marked "keep on
phone". The marks are rules, one per user, in
API_DATA_DIR/phone_sync/<user>.json:

    {"rules": {"Telegram Desktop": true, "Telegram Desktop/Old": false}}

A folder follows its own rule, or the nearest folder above it that has one;
with none, it is not on the phone. So a folder made in the Documents tab or
on the PC stays off the phone until it is turned on, and everything made
later inside a kept folder is kept. The files loose at the top have a rule
of their own, "" (off unless turned on in the Documents tab: none of the
folders' rules reach them, nor they the folders). A folder made on the phone is turned on by the app itself (it says
so here), so it reaches the server and stays.

Paths are within the user's own folder (the WebDAV drive's root), with no
leading or trailing "/". The page sends and shows them as the Documents
tab's paths ("<user>/Films"); the app uses them as stored.
"""
import json
import os
import threading

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from api.auth import require_user
from api.config import API_DATA_DIR
from api.services import phone_sync

PANEL = "media"
# The "documents" counter of GET /api/version: when the user's Documents or
# these rules last changed (api/services/phone_sync.py).
VERSION_NAMES = ["documents"]


def versions(user: str | None) -> dict[str, int]:
    return {"documents": phone_sync.stamp(user) if user else 0}

router = APIRouter(prefix="/api/phone-sync", tags=["phone-sync"])

_DIR = API_DATA_DIR / "phone_sync"
_lock = threading.Lock()


def _file(user: str):
    return _DIR / f"{user}.json"


def _read(user: str) -> dict[str, bool]:
    try:
        data = json.loads(_file(user).read_text())
    except (OSError, ValueError):
        return {}
    rules = data.get("rules", {})
    return {p: v for p, v in rules.items() if isinstance(p, str) and isinstance(v, bool)}


def _write(user: str, rules: dict[str, bool]) -> None:
    _DIR.mkdir(parents=True, exist_ok=True)
    tmp = _file(user).with_suffix(".tmp")
    tmp.write_text(json.dumps({"rules": dict(sorted(rules.items()))}, indent=1))
    os.replace(tmp, _file(user))


def kept(rules: dict[str, bool], rel: str) -> bool:
    """Whether folder `rel` is on the phone: its own rule or the nearest
    above (the top's, "", is for the loose files only)."""
    parts = rel.split("/")
    for i in range(len(parts), 0, -1):
        rule = rules.get("/".join(parts[:i]))
        if rule is not None:
            return rule
    return False


def _inside(user: str, path: str) -> str:
    """A Documents-tab path ("<user>/A/B") as a path in the user's own
    folder ("A/B"); nothing outside their folder, and not the folder itself."""
    parts = [p for p in path.strip().strip("/").split("/") if p]
    if len(parts) < 2 or parts[0] != user or any(p in (".", "..") for p in parts):
        raise HTTPException(400, "only something inside your own Documents folder")
    return "/".join(parts[1:])


class Keep(BaseModel):
    path: str
    keep: bool
    # The app's own paths are already inside the user's folder.
    relative: bool = False


def _answer(user: str, rules: dict[str, bool]) -> dict:
    # The top's rule always, so the app tells "off" from an older server
    # that had none (the files at the top were always kept then).
    rules = {**rules, "": rules.get("", False)}
    return {"rules": rules, "paths": {(f"{user}/{p}" if p else user): v for p, v in rules.items()}}


@router.get("")
def get_rules(user: str = Depends(require_user)):
    """The rules, as paths in the user's own folder (what the app uses) and
    as the Documents tab's paths."""
    return _answer(user, _read(user))


@router.put("")
def put_keep(body: Keep, user: str = Depends(require_user)):
    """One folder kept on the phone or not, and with it everything under it
    (their own rules go). The user's folder itself ("<user>", or "" from the
    app): the files loose at the top, and nothing else."""
    top = body.path.strip("/") == ("" if body.relative else user)
    if top:
        with _lock:
            rules = _read(user)
            rules[""] = body.keep
            _write(user, rules)
        phone_sync.bump(user)
        return _answer(user, rules)
    rel = body.path.strip("/") if body.relative else _inside(user, body.path)
    if not rel or any(p in ("", ".", "..") for p in rel.split("/")):
        raise HTTPException(400, "not a folder in your Documents")
    with _lock:
        rules = {p: v for p, v in _read(user).items() if not p or (p != rel and not p.startswith(rel + "/"))}
        # Only a rule that changes something: the same as above, none.
        if kept(rules, rel) != body.keep:
            rules[rel] = body.keep
        _write(user, rules)
    phone_sync.bump(user)
    return _answer(user, rules)
