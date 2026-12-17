"""Outlook's calendar (the next 10 weeks) into CyanHouse's calendar "DLR", once.

    python sync.py              sync, unless nothing changed since the last sync that worked
    python sync.py --force      sync anyway
    python sync.py --dry-run    read Outlook and say what would be sent; nothing is sent

The old emailSync/syncEmails.py as one run: CyanManager's function "Outlook sync" runs it
when trigger.py says so (every 2 minutes, Outlook running, not on the Cisco VPN).
What it does goes to sync.log; the last sync's fingerprint to .last_sync.
"""
from __future__ import annotations

import logging
import logging.handlers
import sys
from datetime import date
from pathlib import Path

import pythoncom

import cyan_calendar
import outlook

HERE = Path(__file__).resolve().parent
STATE = HERE / ".last_sync"
log = logging.getLogger("outlook_sync")


def main() -> int:
    args = set(sys.argv[1:])
    handlers = [logging.handlers.RotatingFileHandler(HERE / "sync.log", maxBytes=200_000,
                                                     backupCount=1, encoding="utf-8")]
    if sys.stderr:                       # pythonw has none
        handlers.append(logging.StreamHandler())
    logging.basicConfig(level=logging.INFO, handlers=handlers, format="%(asctime)s %(message)s")

    pythoncom.CoInitialize()
    # One local day for both sides: Outlook's window and the range CyanHouse replaces. Two
    # (UTC on one side, or each read on its own across midnight) would delete a day of events.
    today = date.today()
    try:
        events = outlook.appointments(today, weeks=10)
    except Exception:
        log.exception("reading Outlook failed")
        return 1
    fp = outlook.digest(events)

    if "--dry-run" in args:
        for e in events:
            log.info("  %s  %s", e["start"][:16].replace("T", " "), e["subject"])
        log.info("dry run: %d appointments, nothing sent", len(events))
        return 0
    if not events:
        log.info("no appointments read from Outlook: not syncing (it would empty the calendar)")
        return 0
    if "--force" not in args and STATE.is_file() and STATE.read_text().strip() == fp:
        return 0                         # unchanged: quiet
    try:
        result = cyan_calendar.sync_events(events, today)
    except Exception:
        log.exception("sync to CyanHouse failed")
        return 1
    STATE.write_text(fp)
    log.info("%d appointments: CyanHouse deleted %s, created %s, kept %s",
             len(events), result.get("deleted"), result.get("created"), result.get("kept"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
