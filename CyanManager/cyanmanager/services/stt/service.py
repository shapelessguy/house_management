"""STT: the phone's voice assistant and the movies' subtitles.

Whisper (speech to text) and Piper (text to speech) run in this process on the GPU while
the service is on; the language model is at LLM_URL (an OpenAI-compatible chat
completions endpoint) with LLM_TOKEN (.env), and may call any action CyanManager has.
Its packages are in requirements.txt: the page installs them.
"""
from __future__ import annotations

import gc
import json
import logging
import threading
import time
from pathlib import Path

import requests

from cyanmanager.core.actions import Param
from ..base import BaseService

NAME = "STT"
log = logging.getLogger(__name__)
VOICE_NAME = "en_US-lessac-medium"
VOICE_DIR = Path.home() / ".cache" / "whisper" / "piper"
MAX_HISTORY_AGE = 5 * 60   # seconds of silence after which the conversation starts over

SYSTEM_PROMPT = (
    "You are a voice assistant. Keep your answers very short and conversational — "
    "the user is listening to a spoken reply and needs quick, concise information. "
    "You have access to a set of functions to control the user's environment (lights, audio, TV, media, etc.). "
    "Call a function when the user's intent clearly maps to one. "
    "For anything else — questions, chat, opinions — just reply naturally in text. "
    "Never refuse to converse or claim you can only call functions."
)


class SttService(BaseService):
    name = NAME
    description = "Speech to text and back, and the language model: the phone's voice assistant."
    default_enabled = False
    loads_in_background = True       # the models: STARTING until they are on the GPU
    settings = (
        Param("Whisper Model", "string", "Whisper's size", default="medium", choices=("small", "medium", "large")),
        Param("Model", "string", "the language model, as LLM_URL names it", default="", required=False),
    )

    def __init__(self, cm):
        super().__init__(cm)
        self.whisper = None
        self.piper = None
        self._history: list[dict] = []
        self._last_active = 0.0
        self._lock = threading.Lock()

    @property
    def available(self) -> str | None:
        return None                  # its packages: requirements.txt, checked before this

    def on_start(self) -> None:
        self.in_background(self._load)

    def _load(self) -> None:
        import whisper
        from piper import PiperVoice, download_voices
        VOICE_DIR.mkdir(parents=True, exist_ok=True)               # piper does not make it
        download_voices.download_voice(VOICE_NAME, VOICE_DIR)       # nothing if already there
        # on the CPU first: loaded straight onto the GPU, its checkpoint and the model are both there at once
        model = whisper.load_model(self.setting("Whisper Model"), device="cpu").to("cuda")
        voice = PiperVoice.load(str(VOICE_DIR / f"{VOICE_NAME}.onnx"))
        if self._running:
            self.whisper, self.piper = model, voice
            log.info("Whisper loaded")

    def on_stop(self) -> None:
        self.whisper = self.piper = None
        gc.collect()
        try:
            import torch
            torch.cuda.empty_cache()
        except Exception:
            pass

    # ------------------------------------------------------------ speech

    def transcribe(self, pcm: bytes) -> str | None:
        """int16 mono 16 kHz PCM -> text; None if Whisper is not loaded."""
        import numpy as np
        if self.whisper is None:
            return None
        audio = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
        result = self.whisper.transcribe(audio, fp16=True)
        segments = result.get("segments", [])
        if not segments:
            return None
        # likely not speech: a high no_speech_prob or a low avg_logprob everywhere
        if all(seg["no_speech_prob"] > 0.6 or seg["avg_logprob"] < -1.0 for seg in segments):
            return "Please repeat your message"
        return result["text"].strip()

    def transcribe_movie(self, path: str, language: str | None = None, progress: dict | None = None) -> dict | None:
        if self.whisper is None:
            return None
        import tqdm as tqdm_module
        original = tqdm_module.tqdm

        class _Progress(original):          # whisper's own progress bar, mirrored into `progress`
            def update(self, n=1):
                super().update(n)
                if progress is not None and self.total:
                    progress["percent"] = round(100 * self.n / self.total, 1)

        tqdm_module.tqdm = _Progress
        try:
            # no conditioning on the previous text, and a silence threshold: else long silences
            # or music make Whisper repeat the last phrase it locked onto
            options = dict(language=language, fp16=True, verbose=False, beam_size=5, best_of=5,
                           condition_on_previous_text=False, hallucination_silence_threshold=2.0)
            try:
                return self.whisper.transcribe(path, **options)
            except RuntimeError as e:
                # openai-whisper: beam search with word timestamps can fail at random; greedy does not
                if "key.size(1) == value.size(1)" not in str(e):
                    raise
                return self.whisper.transcribe(path, **options | {"beam_size": None, "best_of": None})
        finally:
            tqdm_module.tqdm = original

    def speak(self, text: str) -> tuple[bytes | None, int | None]:
        """Text -> (int16 PCM, sample rate)."""
        if self.piper is None:
            return None, None
        out, rate = bytearray(), None
        for chunk in self.piper.synthesize(text):
            out.extend(chunk.audio_int16_bytes)
            rate = chunk.sample_rate
        return bytes(out), rate

    # ------------------------------------------------------------ the language model

    def ask(self, text: str) -> tuple[str, str | None, dict | None]:
        """(reply, action called or None, its arguments)."""
        url, token = self.env("LLM_URL"), self.env("LLM_TOKEN")
        actions = self.cm.services.actions()
        with self._lock:
            if time.time() - self._last_active > MAX_HISTORY_AGE:
                self._history = []
            self._last_active = time.time()
            self._history.append({"role": "user", "content": text})
            payload = {"model": self.setting("Model"),
                       "messages": [{"role": "system", "content": SYSTEM_PROMPT}] + self._history,
                       "tools": [a.tool() for a in actions.values()], "tool_choice": "auto"}
        try:
            r = requests.post(url, headers={"Authorization": f"Bearer {token}"}, json=payload, timeout=15)
            r.raise_for_status()
            message = r.json()["choices"][0]["message"]
        except Exception:
            log.exception("STT: the language model failed")
            return "An error on the LLM provider has occurred", None, None
        with self._lock:
            if message.get("tool_calls"):
                call = message["tool_calls"][0]
                name = call["function"]["name"]
                raw = call["function"].get("arguments") or "{}"
                args = json.loads(raw) if raw else {}
                self._history.append({"role": "assistant", "tool_calls": message["tool_calls"]})
                self._history.append({"role": "tool", "tool_call_id": call["id"], "content": "done"})
                return f"{name.replace('_', ' ').lower().capitalize()}.", name, args
            reply = (message.get("content") or "").strip()
            self._history.append({"role": "assistant", "content": reply})
            return reply, None, None
