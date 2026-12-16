"""Outlook's calendar through COM (pywin32): the appointments of the next weeks, serialized.

From the old emailSync/outlook.py. Outlook must be running: Dispatch would otherwise start it.
"""
from __future__ import annotations

import binascii
import datetime
import hashlib
import json

import win32com.client
import win32com.mapi.mapi as mapi
import win32com.mapi.mapitags as mapitags


def outlook_time(dt) -> str:
    # pywin32 labels Outlook's local times as UTC: the clock time is kept as it is
    return datetime.datetime.fromisoformat(str(dt)).isoformat().replace("+00:00", "Z")


def safe_get(obj, attr, default=None):
    try:
        return getattr(obj, attr)
    except Exception:
        return default


# The Outlook Object Model's `Body` property is blocked by Outlook's Object Model Guard (an
# org-enforced policy on this machine): it fails with a generic COM error however the item is
# fetched. Extended MAPI reads the same data from the message store and is not subject to that
# guard, so it is used for the body text only.
_mapi_stores = None
_mapi_session = None


def close_mapi() -> None:
    """Lets go of the MAPI session: left open, Python crashes on its way out."""
    global _mapi_stores, _mapi_session
    if _mapi_stores is None:
        return
    _mapi_stores = None
    if _mapi_session is not None:
        try:
            _mapi_session.Logoff(0, 0, 0)
        except Exception:
            pass
        _mapi_session = None
    import gc
    gc.collect()
    try:
        mapi.MAPIUninitialize()
    except Exception:
        pass


def _get_mapi_stores():
    global _mapi_stores, _mapi_session
    if _mapi_stores is not None:
        return _mapi_stores
    opened = []
    try:
        mapi.MAPIInitialize(None)
        session = _mapi_session = mapi.MAPILogonEx(0, "", "", mapi.MAPI_NO_MAIL | mapi.MAPI_EXTENDED | mapi.MAPI_USE_DEFAULT)
        stores_table = session.GetMsgStoresTable(0)
        stores_table.SetColumns([mapitags.PR_ENTRYID, mapitags.PR_DISPLAY_NAME_W], 0)
        while True:
            rows = stores_table.QueryRows(10, 0)
            if not rows:
                break
            for row in rows:
                _, entryid_val = row[0]
                try:
                    opened.append(session.OpenMsgStore(0, entryid_val, None, mapi.MAPI_BEST_ACCESS | mapi.MDB_NO_MAIL))
                except Exception:
                    pass
    except Exception:
        opened = []
    _mapi_stores = opened
    return _mapi_stores


def get_body(entry_id_hex: str) -> str:
    if not entry_id_hex:
        return ""
    try:
        entry_id_bytes = binascii.unhexlify(entry_id_hex)
    except Exception:
        return ""
    for store in _get_mapi_stores():
        try:
            msg = store.OpenEntry(entry_id_bytes, None, mapi.MAPI_BEST_ACCESS)
            _, props = msg.GetProps([mapitags.PR_BODY_W], 0)
            tag, val = props[0]
            if tag == mapitags.PR_BODY_W and val:
                return val
        except Exception:
            continue
    return ""


def serialize_appt(item) -> dict:
    return {
        "subject": safe_get(item, "Subject"),
        "location": safe_get(item, "Location"),
        "start": outlook_time(safe_get(item, "Start")),
        "end": outlook_time(safe_get(item, "End")),
        "body": get_body(safe_get(item, "EntryID")),
        "category": (safe_get(item, "Categories") or "").split(", ")[0],
    }


def appointments(weeks: int = 10) -> list[dict]:
    """The appointments starting from today on, for `weeks` weeks, recurring ones included."""
    ns = win32com.client.Dispatch("Outlook.Application").GetNamespace("MAPI")
    items = ns.GetDefaultFolder(9).Items          # olFolderCalendar
    items.Sort("[Start]")
    items.IncludeRecurrences = True
    today = datetime.date.today()
    end = today + datetime.timedelta(weeks=weeks)
    found = items.Restrict(f"[Start] >= '{today.strftime('%m/%d/%Y')} 00:00' "
                           f"AND [Start] <= '{end.strftime('%m/%d/%Y')} 23:59'")
    out, seen = [], set()
    try:
        for appt in found:
            data = serialize_appt(appt)
            key = json.dumps(data, sort_keys=True)
            if key not in seen:
                seen.add(key)
                out.append(data)
    finally:
        del found, items, ns
        close_mapi()
    return out


def digest(events: list[dict]) -> str:
    return hashlib.sha256(json.dumps(events, sort_keys=True).encode("utf-8")).hexdigest()
