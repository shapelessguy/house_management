"""What the Timer needs from the OS: the platform's "Timer" backend, a window of its own."""
from __future__ import annotations

from typing import Callable, Protocol


class TimerBackend(Protocol):
    def start(self, ring: Callable[[], None]) -> None:
        """Ready to open timers (whatever it keeps running, started now); `ring` when one ends."""
        ...

    def show(self) -> None:
        """Open a timer (one not started yet gives way to it), in front, with the focus."""
        ...

    def stop(self) -> None: ...
