"""What the volume needs from the OS: each platform provides it as its "Volume" backend."""
from __future__ import annotations

from typing import Callable, Protocol


class VolumeBackend(Protocol):
    """The default output's volume, and the symbol shown when it changes."""

    # a change of the volume made elsewhere (the OS's slider, an application): the backend calls
    # on_change(OS level, muted) when it is set (the Volume service sets it), else shows it as is
    on_change: "Callable[[float, bool], None] | None"

    def level(self) -> float:
        """0..1, on the OS's own scale."""
        ...

    def set_level(self, level: float) -> None: ...

    def decibels_at(self, level: float) -> float:
        """What the volume takes off a sound at this level (0..1), in dB: 0 at full, -inf at
        nothing. Each OS has its own curve (cubic on PipeWire; on Windows, each output's,
        as Windows says it)."""
        ...

    def muted(self) -> bool: ...

    def set_muted(self, muted: bool) -> None: ...

    def device(self) -> str:
        """The default output's name."""
        ...

    def outputs(self) -> list[dict]:
        """The outputs there are now: [{"id", "name", "default"}], name as the OS shows it."""
        ...

    def set_output(self, output_id: str) -> None:
        """Make this output (an id from outputs()) the default one."""
        ...

    def start_display(self) -> None:
        """Show our symbol on every change of the volume, whoever makes it, in place of the OS's."""
        ...

    def stop_display(self) -> None:
        """Give the OS its own symbol back."""
        ...

    def show(self, level: float, muted: bool, text: str | None = None) -> None:
        """Show the symbol now (a key pressed at the top or the bottom changes nothing): the meter
        filled to `level` (0..1), `text` the number (by default the level in %)."""
        ...
