"""Power's part on KDE Plasma: the pointer (KWin), the screens' power
(kscreen-doctor's DPMS), the shutdown, restart or sleep (systemd, after a notification with a
countdown), and
the session's end (logind's PrepareForShutdown, held off by a delay inhibitor until the
lights are off).
"""
from __future__ import annotations

import asyncio
import logging
import os
import subprocess
import threading
from typing import Callable

from . import ddc
from .idle import InputIdle
from .kwin import KWinBridge

log = logging.getLogger(__name__)
LOGIND = "org.freedesktop.login1"


def _run(*args: str) -> None:
    subprocess.run(list(args), capture_output=True, timeout=10, check=False)


class KdePower:
    def __init__(self, bridge: KWinBridge):
        self.bridge = bridge
        self._timer: threading.Timer | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._watch: threading.Thread | None = None
        self._input = InputIdle()
        if ddc.available():       # which monitor is on which bus: found now, not when switching them
            threading.Thread(target=ddc.displays, name="ddc detect", daemon=True).start()

    def cursor(self) -> tuple[int, int] | None:
        try:
            p = self.bridge.run("__report({x: workspace.cursorPos.x, y: workspace.cursorPos.y});", timeout=3)
            return int(p["x"]), int(p["y"])
        except Exception:
            return None

    def monitors(self, on: bool, screens: list[dict] | None = None) -> None:
        # every screen: KWin's standby (it cannot do one alone); some: those monitors only,
        # by themselves (DDC/CI), and none else
        if screens is None:
            _run("kscreen-doctor", "--dpms", "on" if on else "off")
            return
        if not ddc.available():
            raise RuntimeError("ddcutil is not installed: it turns single screens on and off")
        ddc.set_power(screens, on)

    def inputs(self, screens: list[dict]) -> dict[str, dict]:
        """{connector: {"current", "choices"}}: the inputs of those monitors that answer DDC/CI."""
        return ddc.inputs(screens) if ddc.available() else {}

    def set_input(self, screens: list[dict], connector: str, value: int) -> None:
        if not ddc.available():
            raise RuntimeError("ddcutil is not installed: it switches the monitors' inputs")
        ddc.set_input(screens, connector, value)

    def input_idle(self) -> float | None:
        """Seconds since the last key, click or move; None if unknown."""
        return self._input.seconds()

    def session_locked(self) -> bool | None:
        # the lock screen is KDE's screen saver: org.freedesktop.ScreenSaver.GetActive -> "(true,)"
        try:
            out = subprocess.run(["gdbus", "call", "--session", "--dest", "org.freedesktop.ScreenSaver",
                                  "--object-path", "/ScreenSaver", "--method", "org.freedesktop.ScreenSaver.GetActive"],
                                 capture_output=True, text=True, timeout=3, check=False).stdout
        except (OSError, subprocess.TimeoutExpired):
            return None
        return True if "true" in out else False if "false" in out else None

    def monitors_on(self) -> bool | None:
        try:
            out = subprocess.run(["kscreen-doctor", "--dpms", "show"], capture_output=True, text=True,
                                 timeout=5, check=False).stdout
        except (OSError, subprocess.TimeoutExpired):
            return None
        modes = [line.rsplit(":", 1)[1].strip() for line in out.splitlines() if line.startswith("dpms mode")]
        return any(m == "on" for m in modes) if modes else None

    # ------------------------------------------------------------ shutdown

    def schedule_power(self, action: str, seconds: int) -> None:
        self.cancel_power()
        verb, title, does = {"shutdown": ("poweroff", "Shutting down", "shuts down"),
                             "restart": ("reboot", "Restarting", "restarts"),
                             "sleep": ("suspend", "Going to sleep", "goes to sleep")}[action]
        _run("notify-send", "-u", "critical", "-a", "CyanManager", "-t", str(seconds * 1000),
             title, f"Nobody is here: the PC {does} in {seconds} s. Move the mouse to stop it.")
        self._timer = threading.Timer(seconds, lambda: _run("systemctl", verb))
        self._timer.daemon = True
        self._timer.start()

    def cancel_power(self) -> None:
        t, self._timer = self._timer, None
        if t is not None:
            t.cancel()

    # ------------------------------------------------------------ the session's end

    def watch_session_end(self, ending: Callable[[], None], cancelled: Callable[[], None]) -> None:
        self.unwatch_session_end()
        loop = asyncio.new_event_loop()
        task = loop.create_task(self._follow(ending, cancelled))
        self._loop, self._task = loop, task

        def run():
            try:
                loop.run_until_complete(task)
            except asyncio.CancelledError:
                pass
            except Exception:
                log.exception("following the session's end failed")
            finally:
                loop.close()
        self._watch = threading.Thread(target=run, name="logind", daemon=True)
        self._watch.start()

    def unwatch_session_end(self) -> None:
        loop, self._loop = self._loop, None
        if loop is not None and not loop.is_closed():
            loop.call_soon_threadsafe(self._task.cancel)
            self._watch.join(3)

    async def _follow(self, ending, cancelled) -> None:
        from dbus_next import BusType, Message, MessageType
        from dbus_next.aio import MessageBus
        bus = await MessageBus(bus_type=BusType.SYSTEM, negotiate_unix_fd=True).connect()
        fd: list[int] = []

        async def inhibit():
            reply = await bus.call(Message(destination=LOGIND, path="/org/freedesktop/login1",
                                           interface="org.freedesktop.login1.Manager", member="Inhibit",
                                           signature="ssss", body=["shutdown", "CyanManager",
                                                                    "Turning the desk lights off", "delay"]))
            if reply.message_type == MessageType.ERROR:
                log.warning("logind refused the inhibitor: %s", reply.body)
                return
            fd.append(reply.unix_fds[0])

        def release():
            while fd:
                try:
                    os.close(fd.pop())
                except OSError:
                    pass

        def on_message(msg) -> None:
            if msg.member != "PrepareForShutdown" or msg.interface != "org.freedesktop.login1.Manager":
                return
            going = bool(msg.body[0])

            async def handle():
                if going:
                    await asyncio.get_running_loop().run_in_executor(None, ending)
                    release()
                else:
                    await asyncio.get_running_loop().run_in_executor(None, cancelled)
                    await inhibit()
            asyncio.ensure_future(handle())

        await bus.call(Message(destination="org.freedesktop.DBus", path="/org/freedesktop/DBus",
                               interface="org.freedesktop.DBus", member="AddMatch", signature="s",
                               body=["type='signal',interface='org.freedesktop.login1.Manager',"
                                     "member='PrepareForShutdown'"]))
        bus.add_message_handler(on_message)
        await inhibit()
        try:
            await asyncio.Event().wait()
        finally:
            release()
            bus.disconnect()
