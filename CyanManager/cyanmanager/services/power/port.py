"""What Power needs from the OS: the platform's "Power" backend."""
from __future__ import annotations

from typing import Callable, Protocol


class PowerBackend(Protocol):
    def cursor(self) -> tuple[int, int] | None:
        """Where the mouse pointer is (it moving is someone at the PC); None if unknown."""
        ...

    def monitors(self, on: bool, screens: list[dict] | None = None) -> None:
        """These screens ({"connector": "DP-2", "name": ...}) on or off, and none else; every one
        if None: standby, any input wakes them."""
        ...

    # optional: a monitor's input (DDC/CI's VCP 60), for Devices; screens: every one connected
    # ({"connector", "name"}), identical monitors told apart by their order
    #   inputs(screens) -> {connector: {"current": 3, "choices": [{"value": 3, "name": "DVI-1"}]}}
    #   set_input(screens, connector, value) -> None

    def session_locked(self) -> bool | None:
        """Whether the session is locked (the lock screen up); None if unknown."""
        ...

    def monitors_on(self) -> bool | None:
        """Whether every screen's standby is over (a key, the mouse...); None if unknown."""
        ...

    def schedule_power(self, action: str, seconds: int) -> None:
        """Shut down, restart or sleep (action: "shutdown", "restart", "sleep") in this many
        seconds, unless cancelled."""
        ...

    def cancel_power(self) -> None: ...

    def watch_session_end(self, ending: Callable[[], None], cancelled: Callable[[], None]) -> None:
        """Call `ending` when the session is ending (log out, shut down), before it does, and
        `cancelled` if that is called off; the OS waits a few seconds for `ending` to return."""
        ...

    def unwatch_session_end(self) -> None: ...
