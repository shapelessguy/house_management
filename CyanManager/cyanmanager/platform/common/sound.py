"""Sounds, on any OS: a file not in WAV is turned into one by ffmpeg (on the PATH), then the
platform's player plays it; a new sound cuts off the one playing."""
from __future__ import annotations

import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from typing import Callable

_NO_WINDOW = {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}


def to_wav(path: Path, volume: float = 1.0) -> bytes:
    gain = [] if volume == 1.0 else ["-filter:a", f"volume={volume:.4f}"]
    r = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-i", str(path), "-vn", *gain, "-f", "wav", "-"],
                       capture_output=True, **_NO_WINDOW)
    if r.returncode != 0 or not r.stdout:
        raise RuntimeError(f"ffmpeg cannot decode {path.name}: {r.stderr.decode(errors='replace').strip()}")
    return r.stdout


class Sound:
    def __init__(self, play_file: Callable[[Path], None], stop: Callable[[], None]):
        """play_file plays a WAV file without waiting; stop cuts off what plays."""
        self._play_file, self._stop = play_file, stop
        self._lock = threading.Lock()
        self._tmp = Path(tempfile.mkdtemp(prefix="cyanmanager-sound-"))
        self._n = 0

    def play(self, path: Path, volume: float = 1.0) -> None:
        """At `volume` (1: as it is), of the file's own loudness."""
        path = Path(path)
        if path.suffix.lower() == ".wav" and volume == 1.0:
            with self._lock:
                self._stop()
                self._play_file(path)
            return
        self.play_wav(to_wav(path, volume))

    def play_wav(self, data: bytes) -> None:
        with self._lock:
            self._stop()
            self._n += 1
            f = self._tmp / f"{self._n % 4}.wav"      # a few in turn: the one playing is not overwritten
            f.write_bytes(data)
            self._play_file(f)


class CommandPlayer:
    """A player program, one sound at a time (pw-play on PipeWire)."""

    def __init__(self, *command: str):
        self.command = list(command)
        self._proc: subprocess.Popen | None = None

    def play(self, path: Path) -> None:
        self._proc = subprocess.Popen(self.command + [str(path)], stdout=subprocess.DEVNULL,
                                      stderr=subprocess.DEVNULL, **_NO_WINDOW)

    def stop(self) -> None:
        p, self._proc = self._proc, None
        if p is not None and p.poll() is None:
            p.terminate()
