"""API Server: the old CyanManager's port 10000, for CyanHouse and the phone (app.py), open
to the network and signed in with CyanHouse's users (auth.py). The page's own API stays on
this PC (cyanmanager/api).
"""
from __future__ import annotations

import logging
import threading
from typing import TYPE_CHECKING

from cyanmanager.core.actions import Param
from ..base import BaseService

if TYPE_CHECKING:
    from ..ports import InputBackend

NAME = "API Server"
log = logging.getLogger(__name__)
PORT = 10000


class ApiServerService(BaseService):
    name = NAME
    description = "API for CyanHouse and the phone."
    default_enabled = True
    settings = (Param("Port", "integer", "where it listens, on every network", default=PORT),)

    def __init__(self, cm, input: "InputBackend | None"):
        super().__init__(cm)
        self.input = input
        self._server = None
        self.users = None

    def on_start(self) -> None:
        import uvicorn
        from .app import create_app
        from .auth import Users
        house = lambda: self.env("CYANHOUSE_URL").rstrip("/")        # noqa: E731
        creds = lambda: (self.env("INSTANCE_ID"), self.env("INSTANCE_TOKEN"))  # noqa: E731
        self.users = Users(house, creds)
        self.users.load()
        app = create_app(self, self.users)
        self._server = uvicorn.Server(uvicorn.Config(app, host="0.0.0.0", port=int(self.setting("Port")),
                                                     log_level="warning", log_config=None,  # under pythonw there is no sys.stdout
                                                     timeout_graceful_shutdown=5))
        self._server_thread = threading.Thread(target=self._server.run, name="api server", daemon=True)
        self._server_thread.start()
        for _ in range(100):                  # up, or failed (the port taken: the old CyanManager?)
            if self._server.started or not self._server_thread.is_alive():
                break
            self._server_thread.join(0.05)
        if not self._server.started:
            self.on_stop()
            raise RuntimeError(f"cannot listen on port {self.setting('Port')} (taken?)")

    def on_stop(self) -> None:
        if self._server is not None:
            self._server.should_exit = True
            self._server_thread.join(10)
            self._server = None
        if self.users is not None:
            self.users.close()

    # ------------------------------------------------------------ what the routes do

    def info(self) -> dict:
        """The volume (0..1, and how many levels above 0: None if the Volume service is off), the output, which of speakers/headphones it is, the TV's state
        the mousepad's light ("on", "off", None: not known) and the media players (CyanHouse's /info)."""
        out: dict = {"volume": None, "steps": None, "device": None, "output": None, "tv": None,
                     "mousepad": None}
        try:
            vol = self.cm.services.get("Volume")
            st = vol.state()
            out["volume"], out["steps"], out["device"] = st["level"], st["steps"], st["device"]
        except Exception:
            pass
        try:
            out["output"] = self.cm.devices.output_role()
        except Exception:
            pass
        try:
            out["tv"] = self.cm.services.get("TV").state()
        except Exception:
            pass
        try:
            out["mousepad"] = self.cm.services.get("Lights").state()
        except Exception:
            pass
        # The programs that can play media now (media.players()), for the PC tab to send its
        # play/pause/next/previous to one; left out where they can't be listed.
        try:
            from cyanmanager.platform import media
            out["players"] = media().players()
        except Exception:
            pass
        return out

    def remote(self, msg: dict) -> None:
        """One message of the mouse pad: move, click, scroll, text, key, window."""
        t = msg.get("t")
        if t == "window":
            return self._window(msg.get("action"))
        if self.input is None:
            raise RuntimeError("no keyboard or mouse on this platform yet")
        if t == "move":
            self.input.move(int(msg.get("dx", 0)), int(msg.get("dy", 0)))
        elif t == "click":
            self.input.click(msg.get("btn", "left"))
        elif t == "scroll":
            self.input.scroll(float(msg.get("dy", 0)))
        elif t == "text":
            for _ in range(max(0, int(msg.get("delete", 0)))):
                self.input.press("backspace")
            if msg.get("insert"):
                self.input.type_text(msg["insert"])
        elif t == "key":
            if msg.get("key"):
                self.input.press(msg["key"])

    def _window(self, action: str | None) -> None:
        """The active window to the screen on the left or right, or maximized/restored."""
        from cyanmanager.core.models import WindowState
        from cyanmanager.core.scanner import take_snapshot
        snap = take_snapshot(self.cm.platform)
        win = next((w for w in snap.windows if w.active), None)
        if win is None:
            return
        if action == "toggle_maximize":
            state = WindowState.NORMAL if win.state == WindowState.MAXIMIZED else WindowState.MAXIMIZED
            self.cm.set_window(win.id, state=state)
            return
        step = {"move_left": -1, "move_right": 1}.get(action or "")
        displays = sorted(snap.displays, key=lambda d: (d.rect.x, d.rect.y))
        if step is None or len(displays) < 2:
            return
        idx = next((i for i, d in enumerate(displays) if d.id == win.display_id), 0)
        target = displays[(idx + step) % len(displays)]
        mode = "maximize" if win.state == WindowState.MAXIMIZED else "keep"
        self.cm.move_window(win.id, target.id, mode)
