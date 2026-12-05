"""What the volume needs from the OS: each platform provides it as its "Volume" backend."""
from __future__ import annotations

from typing import Protocol


class VolumeBackend(Protocol):
    """The default output's volume, and the symbol shown when it changes."""

    def level(self) -> float:
        """0..1, on the OS's own scale."""
        ...

    def set_level(self, level: float) -> None: ...

    def decibels_at(self, level: float) -> float:
        """What the volume takes off a sound at this level (0..1), in dB: 0 at full, -inf at
        nothing. Each OS has its own curve (cubic on PipeWire, gentler on Windows)."""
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

    def show(self, level: float, muted: bool) -> None:
        """Show the symbol now (a key pressed at the top or the bottom changes nothing)."""
        ...
