"""What the default output plays, on Windows: a WASAPI loopback of it (PyAudioWPatch).
Shared mode: the rate and the channels are the device's own; a surround mix comes as its
front left/right. Windows sends nothing while nothing plays."""
from __future__ import annotations

import queue
from array import array

from .volume import _speakers

CHUNK_SECONDS = 0.02


class _Loopback:
    def __init__(self):
        import pyaudiowpatch as pyaudio
        self._pa = pyaudio.PyAudio()          # a new one: PortAudio lists the devices once
        self._q: queue.Queue = queue.Queue(maxsize=50)
        try:
            dev = self._pa.get_default_wasapi_loopback()
            ch = int(dev["maxInputChannels"])
            self.rate, self.channels = int(dev["defaultSampleRate"]), min(ch, 2)
            self.device = dev["name"].removesuffix(" [Loopback]")

            def callback(data, frames, info, status):
                if ch > 2:
                    a = array("h", data)
                    out = array("h", bytes(4 * (len(a) // ch)))
                    out[0::2], out[1::2] = a[0::ch], a[1::ch]
                    data = out.tobytes()
                try:
                    self._q.put_nowait(data)
                except queue.Full:
                    pass
                return None, pyaudio.paContinue

            self._stream = self._pa.open(format=pyaudio.paInt16, channels=ch, rate=self.rate, input=True,
                                         input_device_index=dev["index"],
                                         frames_per_buffer=int(self.rate * CHUNK_SECONDS), stream_callback=callback)
        except Exception:
            self._pa.terminate()
            raise

    def read(self) -> bytes | None:
        try:
            return self._q.get(timeout=0.5)
        except queue.Empty:
            return None

    def close(self) -> None:
        try:
            self._stream.stop_stream()
            self._stream.close()
        finally:
            self._pa.terminate()


class WindowsCapture:
    def default_output(self) -> str:
        return _speakers().id

    def open(self) -> _Loopback:
        return _Loopback()
