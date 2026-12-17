"""The last input of any kind (keys, mouse, pads), from KWin over Wayland (ext_idle_notify_v1):
KDE's GetSessionIdleTime is not there on Wayland. Its own connection, in a thread; KWin says
"idled" after NOTICE of nothing and "resumed" at the next input."""
from __future__ import annotations

import logging
import threading
import time

log = logging.getLogger(__name__)
NOTICE = 1.0        # s


class InputIdle:
    def __init__(self):
        self._last = time.time()
        self._idle = False
        self._started = False
        self._ok = True

    def seconds(self) -> float | None:
        """Seconds since the last input; None if KWin cannot say."""
        if not self._started:
            self._started = True
            threading.Thread(target=self._run, name="input idle", daemon=True).start()
        if not self._ok:
            return None
        return time.time() - self._last if self._idle else 0.0

    def _idled(self, *_):
        self._last, self._idle = time.time() - NOTICE, True

    def _resumed(self, *_):
        self._last, self._idle = time.time(), False

    def _run(self) -> None:
        try:
            from pywayland.client import Display
            from pywayland.protocol.wayland import WlSeat
            from .ext_idle_notify_v1 import ExtIdleNotifierV1
            d = Display()
            d.connect()
            reg = d.get_registry()
            found: dict[str, tuple[int, int]] = {}

            def announced(_r, name, iface, ver):      # must return nothing (pywayland)
                found.setdefault(iface, (name, ver))
            reg.dispatcher["global"] = announced
            d.roundtrip()
            seat = reg.bind(found["wl_seat"][0], WlSeat, 1)
            name, ver = found["ext_idle_notifier_v1"]
            notifier = reg.bind(name, ExtIdleNotifierV1, min(ver, 2))
            # v2: input only, whatever holds the screen awake (a video) does not hide nobody there
            get = notifier.get_input_idle_notification if ver >= 2 else notifier.get_idle_notification
            self._note = get(int(NOTICE * 1000), seat)
            self._note.dispatcher["idled"] = self._idled
            self._note.dispatcher["resumed"] = self._resumed
            d.roundtrip()
            while True:
                d.dispatch(block=True)
        except Exception as e:
            log.info("input idle: %s", e)
            self._ok = False
