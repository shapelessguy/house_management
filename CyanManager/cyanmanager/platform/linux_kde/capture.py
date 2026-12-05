"""What the default output plays, on PipeWire: parec on its monitor source."""
from __future__ import annotations

import select
import subprocess

RATE, CHANNELS = 48000, 2
CHUNK = RATE * CHANNELS * 2 // 50          # 20 ms of s16le


def _pactl(*args: str) -> str:
    return subprocess.run(["pactl", *args], capture_output=True, text=True, timeout=5, check=True).stdout.strip()


class _ParecCapture:
    rate, channels = RATE, CHANNELS

    def __init__(self, sink: str):
        self.device = sink
        for block in _pactl("list", "sinks").split("\n\n"):
            if f"Name: {sink}" in block:
                for line in block.splitlines():
                    if line.strip().startswith("Description:"):
                        self.device = line.split(":", 1)[1].strip()
        self._proc = subprocess.Popen(
            ["parec", f"--device={sink}.monitor", "--format=s16le", f"--rate={RATE}", f"--channels={CHANNELS}",
             "--raw", "--latency-msec=20", "--client-name=CyanManager", "--stream-name=Audio Stream"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)

    def read(self) -> bytes | None:
        out = self._proc.stdout
        if not select.select([out], [], [], 0.5)[0]:
            return None
        return out.read1(CHUNK) if hasattr(out, "read1") else out.read(CHUNK)

    def close(self) -> None:
        self._proc.terminate()
        try:
            self._proc.wait(2)
        except subprocess.TimeoutExpired:
            self._proc.kill()


class KdeCapture:
    def default_output(self) -> str:
        return _pactl("get-default-sink")

    def open(self) -> _ParecCapture:
        return _ParecCapture(self.default_output())
