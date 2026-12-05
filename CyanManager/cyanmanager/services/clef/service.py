"""Clef-flash, Cloudflare's 9B decision model, served by llama.cpp's llama-server.

A GGUF quantization (the BF16 weights do not fit a 12 GB card), in a process of its own:
this starts llama-server, restarts it if it dies, and stops it -- freeing the VRAM -- when
turned off. llama-server downloads the weights itself the first time (6.5 GB for Q4_K_M).
It listens on this PC only (URL); everyone reaches it through the API server, at /clef/...

llama-server is found by the Programs backend: on the PATH, under <config dir>/tools/ (where
its install script puts llama.cpp's CUDA release), or where the old CyanManager kept it.
"""
from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import TYPE_CHECKING

import requests

from cyanmanager.core.actions import Param
from ..base import BaseService

if TYPE_CHECKING:
    from ..ports import Child, ProgramsBackend

NAME = "Clef-flash"
log = logging.getLogger(__name__)
REPO = "ggml-org/Clef-Flash-GGUF"
PORT = 10001
URL = f"http://127.0.0.1:{PORT}"
CONTEXT = 16384         # tokens: the model card's default max_length
RESTART_DELAY = 10      # seconds before relaunching a llama-server that died


class ClefService(BaseService):
    name = NAME
    description = "Clef-flash, the decision model, on llama-server (the API server's /clef/...)."
    default_enabled = False
    loads_in_background = True       # STARTING until llama-server answers /health
    loop_every = 1.0
    settings = (
        Param("Quantization", "string", "the GGUF quantization", default="Q4_K_M", choices=("Q4_K_M", "Q8_0")),
        # a decision model reads its whole prompt in one batch (-ub): its GPU memory grows with it,
        # 4096 needs ~1.3 GB, 8192 ~5 GB, 16384 (the model's own maximum) ~20 GB
        Param("Max prompt", "string", "the longest prompt, in tokens: more takes much more GPU memory",
              default="4096", choices=("2048", "4096", "8192", "16384")),
    )

    def __init__(self, cm, programs: "ProgramsBackend | None"):
        super().__init__(cm)
        self.programs = programs
        self._proc: "Child | None" = None
        self._died_at = 0.0
        self.ready = False

    def _exe(self) -> str | None:
        return self.programs.find("llama-server") if self.programs else None

    @property
    def available(self) -> str | None:
        if self.programs is None:
            return "cannot start programs on this platform yet"
        return None if self._exe() else "llama-server not found (PATH or tools/: Install brings it)"

    def log_path(self) -> Path:
        return Path(self.cm.platform.config_dir) / "logs" / "clef_flash.log"

    def on_start(self) -> None:
        exe = self._exe()
        self.programs.kill(self.programs.running(exe))     # one left by a CyanManager that crashed
        self._proc, self._died_at, self.ready = None, 0.0, False

    def tick(self) -> None:
        if self._proc is None:
            if time.time() - self._died_at > RESTART_DELAY:
                q = self.setting("Quantization")
                log.info("Clef-flash: starting llama-server with %s:%s", REPO, q)
                self.log_path().parent.mkdir(parents=True, exist_ok=True)
                # a decision model reads its whole prompt in one batch: the default 512 refuses longer ones
                batch = self.setting("Max prompt")
                self._proc = self.programs.spawn(
                    [self._exe(), "-hf", f"{REPO}:{q}", "--host", "127.0.0.1", "--port", str(PORT),
                     "-c", str(CONTEXT), "-b", batch, "-ub", batch, "-ngl", "99", "--no-ui"],
                    log=self.log_path())
                self.ready = False
        elif self._proc.poll() is not None:
            code, was_ready = self._proc.poll(), self.ready
            log.warning("Clef-flash: llama-server exited (%s), see %s", code, self.log_path())
            self._proc, self._died_at, self.ready = None, time.time(), False
            if was_ready:          # it ran, then died: start it again
                self.loading()
            else:                  # it never came up: it would again and again; say why, until a restart
                self._died_at = float("inf")
                self.failed(f"llama-server exited ({code}): {self._last_error()}")
        elif not self.ready:
            try:
                self.ready = requests.get(f"{URL}/health", timeout=1).status_code == 200
            except requests.RequestException:
                pass
            if self.ready:
                log.info("Clef-flash loaded")
                self.loaded()

    def _last_error(self) -> str:
        """llama-server's last error line (an " E " one in its log), else its last line."""
        try:
            lines = [l.strip() for l in self.log_path().read_text(encoding="utf-8", errors="replace").splitlines() if l.strip()]
        except OSError:
            return f"see {self.log_path()}"
        errors = [l for l in lines if " E " in l and "exiting" not in l]
        line = (errors[:1] or lines[-1:] or [""])[0]      # the first error is the cause
        return line.split(" E ", 1)[-1].strip()[:240]

    def on_stop(self) -> None:
        p, self._proc, self.ready = self._proc, None, False
        if p is not None:
            p.kill()
            try:
                p.wait(10)
            except Exception:
                pass
