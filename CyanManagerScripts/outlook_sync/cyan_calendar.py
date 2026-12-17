"""CyanHouse's calendar API: the Outlook appointments into the calendar "DLR".

From the old emailSync/cyan_calendar.py. It reads CyanManager's .env (its folder, or
CYANMANAGER_CONFIG): CYANHOUSE_URL, and a sign-in: user/token (a person's: the calendar is
theirs) or else INSTANCE_ID/INSTANCE_TOKEN (CyanManager's own, as its CyanHouse service).
"""
from __future__ import annotations

import base64
import json
import os
from datetime import date, datetime, timedelta
from pathlib import Path

import requests

CYAN_CALENDAR_NAME = "DLR"
SIGN_INS = (("user", "token"), ("INSTANCE_ID", "INSTANCE_TOKEN"))


def env_path() -> Path:
    config = os.environ.get("CYANMANAGER_CONFIG")
    base = Path(config) if config else Path(__file__).resolve().parents[2] / "CyanManager"
    return base / ".env"


def _env() -> tuple[str, str, str]:
    """(CyanHouse's URL, user, token)."""
    path = env_path()
    if not path.is_file():
        raise RuntimeError(f"no {path}: CyanManager's .env, with CYANHOUSE_URL and user/token")
    out = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, _, v = line.partition("=")
            v = v.strip()
            if len(v) >= 2 and v[0] == v[-1] and v[0] in "'\"":
                v = v[1:-1]
            out[k.strip().removeprefix("export ").strip()] = v
    url = out.get("CYANHOUSE_URL", "")
    sign_in = next(((out[u], out[t]) for u, t in SIGN_INS if out.get(u) and out.get(t)), None)
    missing = ([] if url else ["CYANHOUSE_URL"]) + ([] if sign_in else ["user and token"])
    if missing:
        raise RuntimeError(f"{path} lacks {', '.join(missing)}")
    if "://" not in url:
        url = "https://" + url
    return url.rstrip("/"), *sign_in


def _session() -> tuple[requests.Session, str]:
    url, user, token = _env()
    session = requests.Session()
    raw = f"{user}:{token}".encode("utf-8")
    session.headers["Authorization"] = "Basic " + base64.b64encode(raw).decode("ascii")
    return session, url


def _get_or_create_calendar_id(session, base) -> int:
    resp = session.get(f"{base}/api/calendar/calendars", timeout=15)
    resp.raise_for_status()
    for cal in resp.json():
        if cal["name"] == CYAN_CALENDAR_NAME:
            return cal["id"]
    resp = session.post(f"{base}/api/calendar/calendars", json={"name": CYAN_CALENDAR_NAME}, timeout=15)
    resp.raise_for_status()
    for cal in resp.json():
        if cal["name"] == CYAN_CALENDAR_NAME:
            return cal["id"]
    raise RuntimeError(f"Failed to create or find calendar {CYAN_CALENDAR_NAME!r}")


def _split_iso(ts: str) -> tuple[str, str]:
    dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    return dt.strftime("%Y-%m-%d"), dt.strftime("%H:%M")


def _bump_zero_duration(start_time: str, end_time: str) -> str:
    """CyanHouse rejects a same-day event whose end_time isn't after its start_time. Outlook
    sometimes reports zero-duration appointments (a reminder-only entry): those get 15 minutes
    instead of failing the whole bulk insert."""
    start_dt = datetime.strptime(start_time, "%H:%M")
    end_dt = datetime.strptime(end_time, "%H:%M")
    if end_dt <= start_dt:
        end_dt = min(start_dt + timedelta(minutes=15), start_dt.replace(hour=23, minute=59))
    return end_dt.strftime("%H:%M")


def _build_description(data: dict) -> str:
    parts = []
    location = (data.get("location") or "").strip()
    if location:
        parts.append(f"Loc: {location}")
    category = (data.get("category") or "").strip()
    if category:
        parts.append(f"Category: {category}")
    body = (data.get("body") or "").strip()
    if body:
        parts.append(body)
    return "\n".join(parts)


def to_cyan_event(data: dict, calendar_id: int) -> dict:
    start_date, start_time = _split_iso(data["start"])
    end_date, end_time = _split_iso(data["end"])
    if start_date == end_date:
        end_time = _bump_zero_duration(start_time, end_time)
    return {
        "title": data.get("subject") or "(no title)",
        "description": _build_description(data),
        "start_date": start_date,
        "end_date": end_date,
        "all_day": False,
        "start_time": start_time,
        "end_time": end_time,
        "calendar_id": calendar_id,
    }


def sync_events(outlook_events: list[dict], from_date: date) -> dict:
    """CyanHouse deletes the calendar's events from `from_date` on that aren't in this list,
    inserts the ones it doesn't already have, and leaves the rest alone. `from_date` must be
    the day the Outlook window starts on: an earlier one would delete the events in between."""
    session, base = _session()
    calendar_id = _get_or_create_calendar_id(session, base)
    events = [to_cyan_event(data, calendar_id) for data in outlook_events]
    resp = session.put(f"{base}/api/calendar/events/sync",
                       params={"from_date": from_date.isoformat(), "calendar_id": calendar_id}, json=events, timeout=15)
    if not resp.ok:
        print(f"Sync failed ({resp.status_code}): {resp.text}")
        for i, ev in enumerate(events):
            print(f"  [{i}]", json.dumps(ev))
    resp.raise_for_status()
    return resp.json()
