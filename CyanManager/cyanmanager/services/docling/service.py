"""Docling (IBM): PDF, Office files, HTML and images to Markdown, on the GPU.

The models run in this process: turning it on loads them onto CUDA (downloading them the
first time, into HuggingFace's cache), off frees the VRAM. Everyone reaches it through the
API server: POST /docling/start with the document as the body, then
GET /docling/status/{job_id} until it is done. Its packages are in requirements.txt: the page installs them.
"""
from __future__ import annotations

import gc
import logging
import threading
import time

from cyanmanager.core.actions import Param
from ..base import BaseService

NAME = "Docling"
log = logging.getLogger(__name__)
FORMATS = ("markdown", "html", "json", "text")


def build_converter(ocr: bool):
    from docling.datamodel.accelerator_options import AcceleratorDevice, AcceleratorOptions
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import PdfPipelineOptions, RapidOcrOptions
    from docling.document_converter import DocumentConverter, ImageFormatOption, PdfFormatOption

    options = PdfPipelineOptions(
        do_ocr=ocr,
        ocr_options=RapidOcrOptions(backend="torch"),     # its "auto" would take a CPU onnxruntime first
        do_table_structure=True,
        generate_picture_images=True, images_scale=2.0,   # pictures for ?images=embedded, at 2x the page
        accelerator_options=AcceleratorOptions(device=AcceleratorDevice.CUDA),
    )
    converter = DocumentConverter(format_options={
        InputFormat.PDF: PdfFormatOption(pipeline_options=options),
        InputFormat.IMAGE: ImageFormatOption(pipeline_options=options),
    })
    converter.initialize_pipeline(InputFormat.PDF)        # the models now, not on the first document
    return converter


class DoclingService(BaseService):
    name = NAME
    description = "Documents to Markdown on the GPU (the API server's /docling/...)."
    default_enabled = False
    loads_in_background = True       # the models: STARTING until they are on the GPU
    settings = (Param("OCR", "boolean", "read the text of scanned pages", default=True),)

    def __init__(self, cm):
        super().__init__(cm)
        self._converter = None
        self._lock = threading.Lock()        # one document at a time on the GPU

    @property
    def available(self) -> str | None:
        import torch                 # installed: requirements.txt is checked before this
        return None if torch.cuda.is_available() else "CUDA is not available"

    def on_start(self) -> None:
        self.in_background(self._load)

    def _load(self) -> None:
        conv = build_converter(bool(self.setting("OCR")))
        if self._running:
            self._converter = conv
            log.info("Docling loaded")

    def on_stop(self) -> None:
        with self._lock:              # not under a conversion still running
            self._converter = None
        gc.collect()
        try:
            import torch
            torch.cuda.empty_cache()
        except Exception:
            pass

    def convert(self, path: str, fmt: str = "markdown", images: bool = False,
                progress: dict | None = None) -> dict | None:
        """Convert the file at path; None if Docling is not loaded. images puts the pictures
        into Markdown and HTML as base64 PNGs instead of placeholders."""
        from docling_core.types.doc import ImageRefMode
        if self._converter is None:
            return None
        with self._lock:
            conv = self._converter
            if conv is None:
                return None
            if progress is not None:
                progress["status"] = "running"
                progress["started"] = time.time()
            document = conv.convert(path).document
        mode = ImageRefMode.EMBEDDED if images else ImageRefMode.PLACEHOLDER
        if fmt == "html":
            content = document.export_to_html(image_mode=mode)
        elif fmt == "json":
            content = document.export_to_dict()
        elif fmt == "text":
            content = document.export_to_text()
        else:
            content = document.export_to_markdown(image_mode=mode)
        return {"content": content, "pages": len(document.pages)}
