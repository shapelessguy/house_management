"""What the audio stream needs from the OS: the platform's "Audio Stream" backend."""
from __future__ import annotations

from typing import Protocol


class Capture(Protocol):
    """What the default output plays, as it plays it: int16 little-endian PCM, interleaved."""
    rate: int
    channels: int          # 1 or 2: a surround mix comes as its front left/right
    device: str

    def read(self) -> bytes | None:
        """The next ~20 ms; None if nothing came within a moment (silence), b"" once closed
        or broken."""
        ...

    def close(self) -> None: ...


class AudioCaptureBackend(Protocol):
    def default_output(self) -> str:
        """The default output's id: a capture stays on the device it was opened on."""
        ...

    def open(self) -> Capture: ...
