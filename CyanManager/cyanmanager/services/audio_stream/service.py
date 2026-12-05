"""Audio Stream: what this PC plays, for whoever listens on the API server's /ws/audio.

The default output's mix, captured only while someone listens; when the default output
changes (speakers, headphones) the capture is reopened on the new one. A listener gets
    {"type": "format", "rate": 48000, "channels": 2, "device": "..."}
        first, and again whenever the device (and maybe the format) changes
    bytes
        int16 little-endian PCM, channels interleaved, ~20 ms each
and None when the service stops. Nothing may come while nothing plays: a gap is silence.
The capture is the platform's ("Audio Stream" backend).
"""
from __future__ import annotations

import asyncio
import logging
import threading
from typing import TYPE_CHECKING

from ..base import BaseService

if TYPE_CHECKING:
    from .port import AudioCaptureBackend, Capture

NAME = "Audio Stream"
log = logging.getLogger(__name__)
MAX_QUEUED = 25         # chunks (~0.5 s): a listener further behind loses the oldest
RETRY = 5.0             # seconds before trying again a device that failed
CHECK_DEVICE = 0.5      # seconds between looks at the default output


class Listener:
    """One /ws/audio connection: what the capture thread hands to its event loop."""

    def __init__(self, loop: asyncio.AbstractEventLoop):
        self.loop = loop
        self.queue: asyncio.Queue = asyncio.Queue(maxsize=MAX_QUEUED)

    def push(self, item) -> None:
        self.loop.call_soon_threadsafe(self._put, item)

    def _put(self, item) -> None:
        if self.queue.full():
            self.queue.get_nowait()
        self.queue.put_nowait(item)


class AudioStreamService(BaseService):
    name = NAME
    description = "What this PC plays, streamed to the phone (the API server's /ws/audio)."
    default_enabled = True
    loop_every = 0.0

    def __init__(self, cm, backend: "AudioCaptureBackend | None"):
        super().__init__(cm)
        self.backend = backend
        self._lock = threading.Lock()
        self._listeners: set[Listener] = set()
        self._format: dict | None = None
        self._wake = threading.Event()

    @property
    def available(self) -> str | None:
        return None if self.backend is not None else "no audio capture on this platform yet"

    # ------------------------------------------------------------ listeners

    def listen(self, loop: asyncio.AbstractEventLoop) -> Listener | None:
        """A new listener on `loop`; None when the service is not running."""
        with self._lock:
            if not self._running:
                return None
            listener = Listener(loop)
            self._listeners.add(listener)
            if self._format:
                listener.push(self._format)
        self._wake.set()
        return listener

    def stop_listening(self, listener: Listener) -> None:
        with self._lock:
            self._listeners.discard(listener)

    def _broadcast(self, item) -> None:
        with self._lock:
            for listener in self._listeners:
                listener.push(item)

    # ------------------------------------------------------------ the capture

    def tick(self) -> None:
        """One capture, from the first listener to the last, or to a change of output."""
        if not self._listeners:
            self._wake.wait(0.5)
            self._wake.clear()
            return
        try:
            device = self.backend.default_output()
            cap = self.backend.open()
        except Exception as e:
            log.warning("Audio Stream: cannot capture the default output, again in %ss: %s", RETRY, e)
            self.sleep(RETRY)
            return
        fmt = {"type": "format", "rate": cap.rate, "channels": cap.channels, "device": cap.device}
        with self._lock:
            self._format = fmt
        self._broadcast(fmt)
        log.info("Audio Stream: capturing %s (%s Hz, %s ch)", cap.device, cap.rate, cap.channels)
        changed = threading.Event()
        threading.Thread(target=self._watch_device, args=(device, changed), daemon=True).start()
        try:
            while self._listeners and not self._stop.is_set() and not changed.is_set():
                data = cap.read()
                if data is None:
                    continue
                if not data:
                    break
                self._broadcast(data)
        finally:
            changed.set()
            cap.close()
            with self._lock:
                self._format = None
        if not self._listeners:
            log.info("Audio Stream: nobody listening, capture stopped")

    def _watch_device(self, device: str, changed: threading.Event) -> None:
        while not changed.wait(CHECK_DEVICE):
            try:
                if self.backend.default_output() != device:
                    changed.set()
            except Exception:
                pass

    def on_stop(self) -> None:
        with self._lock:
            for listener in self._listeners:
                listener.push(None)
            self._listeners.clear()

    def stop(self) -> None:
        self._wake.set()
        super().stop()
