"""What several services need from the OS, each a backend of its own in Platform.backends
(under the names below): a service that needs one takes it from there, as its own port.
"""
from __future__ import annotations

from pathlib import Path
from typing import Protocol, Sequence

INPUT = "Input"
SOUND = "Sound"
PROGRAMS = "Programs"


class InputBackend(Protocol):
    """Pressing keys and moving the mouse, as if at the PC (the phone's remote, the media keys)."""

    def move(self, dx: int, dy: int) -> None:
        """The pointer, by this much (as a mouse moves it)."""
        ...

    def click(self, button: str = "left") -> None: ...

    def scroll(self, steps: float) -> None:
        """Wheel notches, parts of one too: up if positive."""
        ...

    def type_text(self, text: str) -> None:
        """Type it where the cursor is, whatever the keyboard layout."""
        ...

    def press(self, key: str) -> None:
        """A key, or a chord, by name: "enter", "backspace", "ctrl+c", "play/pause",
        "next track", "previous track", "left"..."""
        ...

    def screenshot(self, window: bool = False) -> None:
        """The OS's screenshot of a region (or of the active window), as its tool takes it."""
        ...


class SoundBackend(Protocol):
    def play(self, path: Path, volume: float = 1.0) -> None:
        """Play a sound file (wav, mp3, m4a...) without waiting, at `volume` of its own
        loudness; it cuts off any playing."""
        ...

    def play_wav(self, data: bytes) -> None:
        """Play a WAV in memory without waiting."""
        ...


class Child(Protocol):
    pid: int

    def poll(self) -> int | None: ...

    def kill(self) -> None: ...

    def wait(self, timeout: float | None = None) -> int: ...


class ProgramsBackend(Protocol):
    """Programs a service keeps running (llama-server, OpenRGB, a helper)."""

    def find(self, name: str) -> str | None:
        """Where a program is: on the PATH, or where this OS installs it; None if nowhere."""
        ...

    def spawn(self, argv: Sequence[str], log: Path | None = None) -> Child:
        """Start it in the background (no window), its output into `log`."""
        ...

    def running(self, path: str) -> list[int]:
        """The processes of this program file."""
        ...

    def kill(self, pids: Sequence[int]) -> None: ...
