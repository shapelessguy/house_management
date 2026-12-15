"""Prime Web booking page: Kommen / Gehen and how long today is booked, on http://127.0.0.1:8764/.

    python app.py           the real Prime Web (the buttons book for real)
    python app.py --fake    a simulated Prime Web, for trying the page: nothing is booked
    python app.py --fake --fake-hours 9.5   simulated, booked in 9.5 h ago (the warnings)
    python app.py --fake --fake-empty       simulated, nothing booked yet (the morning alarm, 8-12)
    python app.py --fake --fake-hours 10.2 --fake-fail-out   the automatic Gehen failing
    python app.py --no-alarms               the page only: no alarm windows, no automatic Gehen

Alarm windows (alarms.py, PySide6): book in 8:00-12:00 while nothing is booked today, book out
from 8 h worked, and at 9:40 h worked the server books Gehen by itself (5 tries, 5 minutes apart).

Prime Web credits at most 10 h a day, and 30 min less for a stretch longer than 5 h (lunch);
the page counts the same way. Prime Web is read every 5 minutes, so the page knows the day's bookings after a restart
without a click; a booking reads it again at once. The page asks this server, never Prime Web.

    GET  /                  the page (static/); /static/... its icons and app manifest
    GET  /api/state         today's bookings as last read, worked time, saldo, when read
    POST /api/refresh       read Prime Web now
    POST /api/book/in       book KOMMEN (only if not booked in), then read again
    POST /api/book/out      book GEHEN (only if booked in), then read again

Run with CyanManager's .venv (fastapi, uvicorn).
"""
from __future__ import annotations

import argparse
import re
import signal
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

PORT = 8764
POLL_SECONDS = 5 * 60
DEFAULT_TARGET_MIN = 7 * 60 + 48     # a day's target, until Prime Web's saldo says otherwise
LUNCH_AFTER, LUNCH = 5 * 60, 30      # a stretch booked in for more than 5 h loses 30 min
DAY_MAX = 10 * 60                    # more than 10 h a day are not booked
STATIC = Path(__file__).resolve().parent / "static"
_TIME = re.compile(r"(\d{1,2}):(\d\d)")


def _minutes(text: str | None) -> int | None:
    """'09:51/VK' -> 591; no time in it -> None."""
    m = _TIME.search(text or "")
    return int(m[1]) * 60 + int(m[2]) if m else None


def _saldo_minutes(text: str | None) -> int | None:
    """'-1:45' -> -105."""
    m = re.fullmatch(r"\s*([+-]?)(\d+):(\d\d)\s*", text or "")
    if not m:
        return None
    v = int(m[2]) * 60 + int(m[3])
    return -v if m[1] == "-" else v


def _credit(stretch: int) -> int:
    """Minutes credited for a stretch booked in: past 5 h, up to 30 min for lunch come off."""
    return stretch - min(LUNCH, max(0, stretch - LUNCH_AFTER))


# ------------------------------------------------------------------ sources


class RealPrimeWeb:
    fake = False

    def buchungen(self) -> dict:
        import primeweb
        return primeweb.buchungen()

    def book_in(self) -> dict:
        import primeweb
        return primeweb.book_in()

    def book_out(self) -> dict:
        import primeweb
        return primeweb.book_out()


class FakePrimeWeb:
    """Answers like Buchungen.ps1, from memory: booked in since this morning, one break."""
    fake = True
    DELAY = 1.5        # a real call logs in first: about this long

    def __init__(self, hours: float | None = None, empty: bool = False, fail_out: bool = False):
        now = datetime.now()
        self.fail_out = fail_out
        if empty:                      # nothing booked today yet
            self.rows = []
            return
        if hours is not None:          # booked in that long ago, in one stretch
            since = now - timedelta(hours=hours)
            self.rows = [{"Kommen": since.strftime("%H:%M") + "/VK", "Gehen": ""}]
            return
        start = now.replace(hour=max(now.hour - 4, 0), minute=12, second=0)
        self.rows = [{"Kommen": start.strftime("%H:%M") + "/VK", "Gehen": "12:03"},
                     {"Kommen": "12:41", "Gehen": ""}]
        if _minutes(self.rows[0]["Kommen"]) >= 12 * 60 + 3:   # started after noon: no break
            self.rows = [{"Kommen": self.rows[0]["Kommen"], "Gehen": ""}]

    def _answer(self) -> dict:
        time.sleep(self.DELAY)
        last = self.rows[-1] if self.rows else None
        booked_in = bool(last and _minutes(last["Kommen"]) is not None and _minutes(last["Gehen"]) is None)
        closed = Booking._closed_minutes({"Buchungen": self.rows})
        s = closed - DEFAULT_TARGET_MIN
        return {"Datum": datetime.now().strftime("%d.%m."), "Eingebucht": booked_in,
                "Buchungen": [dict(r) for r in self.rows],
                "Tagessaldo": f"{'-' if s < 0 else ''}{abs(s) // 60}:{abs(s) % 60:02d}"}

    def buchungen(self) -> dict:
        return self._answer()

    def book_in(self) -> dict:
        self.rows.append({"Kommen": datetime.now().strftime("%H:%M"), "Gehen": ""})
        return self._answer()

    def book_out(self) -> dict:
        if self.fail_out:
            time.sleep(self.DELAY)
            raise RuntimeError("Prime Web did not record the booking: still booked in (simulated)")
        self.rows[-1]["Gehen"] = datetime.now().strftime("%H:%M")
        return self._answer()


# ------------------------------------------------------------------ state


class Booking:
    def __init__(self, source):
        self.source = source
        self.lock = threading.Lock()          # one Prime Web call at a time
        self.raw: dict | None = None
        self.read_at: float | None = None
        self.error: str | None = None
        self.busy: str | None = None          # "refresh" / "in" / "out" while a call runs
        self.book_error: str | None = None    # the last booking's failure: stays until the next booking
        self.target_min = DEFAULT_TARGET_MIN

    def _call(self, what: str, fn) -> None:
        with self.lock:
            self.busy = what
            try:
                raw = fn()
                self.raw, self.read_at, self.error = raw, time.time(), None
                self._learn_target(raw)
            except Exception as e:            # Prime Web down, login refused...: the page says so
                self.error = str(e) or type(e).__name__
            finally:
                self.busy = None

    def _learn_target(self, raw: dict) -> None:
        """Booked out, the saldo is closed work minus the target: keep that target."""
        saldo = _saldo_minutes(raw.get("Tagessaldo"))
        if saldo is not None and not raw.get("Eingebucht"):
            target = self._closed_minutes(raw) - saldo
            if 0 < target <= 12 * 60:
                self.target_min = target

    @staticmethod
    def _closed_minutes(raw: dict) -> int:
        """What Prime Web credits for the stretches booked out already (the page adds the open one)."""
        return min(DAY_MAX, sum(_credit(g - k) for r in raw.get("Buchungen") or []
                                if (k := _minutes(r.get("Kommen"))) is not None
                                and (g := _minutes(r.get("Gehen"))) is not None and g >= k))

    def refresh(self) -> None:
        self._call("refresh", self.source.buchungen)

    def read_date(self):
        """The day the bookings held were read on (None before the first read)."""
        return datetime.fromtimestamp(self.read_at).date() if self.read_at else None

    def worked_min(self, now: datetime) -> int:
        """Credited minutes today as the page counts them: the open stretch runs until now."""
        raw, total = self.raw or {}, 0
        rows = raw.get("Buchungen") or []
        for i, r in enumerate(rows):
            k, g = _minutes(r.get("Kommen")), _minutes(r.get("Gehen"))
            if g is None and raw.get("Eingebucht") and i == len(rows) - 1:
                g = now.hour * 60 + now.minute
            if k is not None and g is not None and g >= k:
                total += _credit(g - k)
        return min(DAY_MAX, total)

    def book(self, direction: str, auto: bool = False) -> None:
        """Reads first: a click on a state Prime Web is already in books nothing."""
        self.refresh()
        if self.error:
            return
        booked_in = bool(self.raw and self.raw.get("Eingebucht"))
        self.book_error = None
        if direction == "in" and not booked_in:
            self._call("in", self.source.book_in)
        elif direction == "out" and booked_in:
            self._call("out", self.source.book_out)
        else:
            return
        what = ("automatic " if auto else "") + ("Kommen" if direction == "in" else "Gehen")
        if self.error:
            self.book_error = f"{what} at {datetime.now():%H:%M} failed: {self.error}"
            _log(self.book_error)
        else:
            _log(f"{what} booked")
        self.refresh()                        # what Prime Web holds now, whatever happened

    def state(self) -> dict:
        raw = self.raw or {}
        rows = [{"in": _minutes(r.get("Kommen")), "out": _minutes(r.get("Gehen")),
                 "in_text": r.get("Kommen") or "", "out_text": r.get("Gehen") or ""}
                for r in raw.get("Buchungen") or []]
        booked_in = bool(raw.get("Eingebucht"))
        open_since = rows[-1]["in"] if booked_in and rows else None
        return {
            "fake": self.source.fake,
            "loaded": self.raw is not None,
            "date": raw.get("Datum"),
            "booked_in": booked_in,
            "rows": rows,
            "closed_min": self._closed_minutes(raw),
            "open_since_min": open_since,          # minutes after midnight of the open Kommen
            "saldo_text": raw.get("Tagessaldo"),
            "target_min": self.target_min,
            "read_at": self.read_at,
            "next_read_at": (self.read_at or time.time()) + POLL_SECONDS,
            "error": self.error,
            "book_error": self.book_error,
            "busy": self.busy,
            "now": time.time(),
        }


def _log(line: str) -> None:
    """Bookings, done or failed, in primeweb.log next to this file."""
    with open(Path(__file__).with_name("primeweb.log"), "a", encoding="utf-8") as f:
        f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S}  {line}\n")


def poll(booking: Booking) -> None:
    while True:
        booking.refresh()
        time.sleep(POLL_SECONDS)


def create_app(booking: Booking) -> FastAPI:
    app = FastAPI(title="Prime Web")
    app.mount("/static", StaticFiles(directory=STATIC), name="static")   # icons, the app manifest

    @app.get("/")
    def page():
        return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})


    @app.get("/api/state")
    def state():
        return booking.state()

    @app.post("/api/refresh")
    def refresh():
        booking.refresh()
        return booking.state()

    @app.post("/api/book/{direction}")
    def book(direction: str):
        if direction not in ("in", "out"):
            raise HTTPException(404, "in or out")
        booking.book(direction)
        return booking.state()

    return app


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--fake", action="store_true", help="a simulated Prime Web: nothing is booked")
    ap.add_argument("--fake-hours", type=float, help="with --fake: booked in that many hours ago")
    ap.add_argument("--fake-empty", action="store_true", help="with --fake: nothing booked today yet")
    ap.add_argument("--fake-fail-out", action="store_true", help="with --fake: every Gehen fails")
    ap.add_argument("--no-alarms", action="store_true", help="no alarm windows, no automatic Gehen")
    ap.add_argument("--port", type=int, default=PORT)
    args = ap.parse_args()
    source = (FakePrimeWeb(args.fake_hours, empty=args.fake_empty, fail_out=args.fake_fail_out)
              if args.fake else RealPrimeWeb())
    booking = Booking(source)
    threading.Thread(target=poll, args=(booking,), daemon=True).start()
    server = uvicorn.Server(uvicorn.Config(create_app(booking), host="127.0.0.1", port=args.port, log_level="warning"))
    if args.no_alarms:
        server.run()
        return
    threading.Thread(target=server.run, daemon=True).start()   # Qt wants the main thread
    signal.signal(signal.SIGINT, signal.SIG_DFL)                # Ctrl+C still ends it from a console
    import alarms
    alarms.run(booking)


if __name__ == "__main__":
    main()
