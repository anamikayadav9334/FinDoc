"""Read one page. Runs inside the sandbox process (untrusted files, time limit).

The OCR engine is created once per sandbox process and reused.
"""

from __future__ import annotations

import io
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image, ImageOps

from backend.adapters.ocr.base import OcrEngine, Segment
from backend.core.pipeline.intake import FileKind
from backend.core.pipeline.prepare import prepare
from backend.core.pipeline.read import (
    TextSource,
    group_lines,
    has_text_layer,
    is_hard_scan,
    page_text,
    weighted_confidence,
)

PAGE_IMAGE_QUALITY = 82


@dataclass(frozen=True)
class ReadConfig:
    dpi: int
    models_dir: Path | None
    hard_scan_confidence: float
    use_tesseract_fallback: bool = True


@dataclass
class PageRead:
    page_no: int
    text_source: TextSource
    text: str
    lines: list[dict[str, Any]]
    ocr_confidence: float | None
    hard_scan: bool
    width: int
    height: int
    engine: str
    image_jpeg: bytes
    prep: dict[str, Any] = field(default_factory=dict)


_engine: OcrEngine | None = None


def _get_engine(cfg: ReadConfig) -> OcrEngine:
    global _engine
    if _engine is None:
        from backend.adapters.ocr.rapid import RapidOcrEngine

        _engine = RapidOcrEngine(cfg.models_dir)
    return _engine


def _ocr(img: Any, cfg: ReadConfig) -> tuple[list[Segment], str]:
    engine = _get_engine(cfg)
    try:
        segments = engine.read(img)
        if segments:
            return segments, engine.name
    except Exception:
        if not cfg.use_tesseract_fallback:
            raise
    from backend.adapters.ocr.tesseract import TesseractEngine, tesseract_available

    if cfg.use_tesseract_fallback and tesseract_available():
        return TesseractEngine().read(img), "tesseract"
    return [], engine.name


def _jpeg(img_bgr: Any) -> bytes:
    ok, buf = cv2.imencode(".jpg", img_bgr, [cv2.IMWRITE_JPEG_QUALITY, PAGE_IMAGE_QUALITY])
    if not ok:
        raise RuntimeError("could not encode page image")
    return bytes(buf.tobytes())


def _pil_to_bgr(im: Image.Image) -> Any:
    return cv2.cvtColor(np.asarray(im.convert("RGB")), cv2.COLOR_RGB2BGR)


def _ocr_page(page_no: int, img_bgr: Any, cfg: ReadConfig) -> PageRead:
    clean, info = prepare(img_bgr)
    segments, engine = _ocr(clean, cfg)
    lines = group_lines(segments)
    text = page_text(lines)
    conf = weighted_confidence(segments) if segments else None
    h, w = clean.shape[:2]
    return PageRead(
        page_no=page_no,
        text_source="ocr",
        text=text,
        lines=[ln.as_dict() for ln in lines],
        ocr_confidence=round(conf, 4) if conf is not None else None,
        hard_scan=is_hard_scan("ocr", text, conf, cfg.hard_scan_confidence),
        width=w,
        height=h,
        engine=engine,
        image_jpeg=_jpeg(clean),
        prep=info.as_dict(),
    )


def read_pdf_page(data: bytes, index: int, cfg: ReadConfig) -> PageRead:
    """Exact text from the PDF text layer when present; otherwise OCR the rendered page."""
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(data)
    try:
        page = pdf[index]
        scale = cfg.dpi / 72
        _, height_pt = page.get_size()
        textpage = page.get_textpage()
        segments = []
        for i in range(textpage.count_rects()):
            left, bottom, right, top = textpage.get_rect(i)
            text = textpage.get_text_bounded(left, bottom, right, top).strip()
            if text:
                box = (
                    round(left * scale),
                    round((height_pt - top) * scale),
                    round(right * scale),
                    round((height_pt - bottom) * scale),
                )
                segments.append(Segment(" ".join(text.split()), 1.0, box))
        image = _pil_to_bgr(page.render(scale=scale).to_pil())
    finally:
        pdf.close()

    lines = group_lines(segments)
    text = page_text(lines)
    if not has_text_layer(text):
        return _ocr_page(index + 1, image, cfg)
    h, w = image.shape[:2]
    return PageRead(
        page_no=index + 1,
        text_source="pdf_text",
        text=text,
        lines=[ln.as_dict() for ln in lines],
        ocr_confidence=None,
        hard_scan=False,
        width=w,
        height=h,
        engine="pdf_text",
        image_jpeg=_jpeg(image),
    )


def read_image(data: bytes, kind: FileKind, cfg: ReadConfig) -> PageRead:
    """Photos and screenshots: honour EXIF rotation, clean up, OCR."""
    if kind is FileKind.HEIC:
        from pillow_heif import register_heif_opener

        register_heif_opener()
    with Image.open(io.BytesIO(data)) as im:
        upright = ImageOps.exif_transpose(im) or im
        bgr = _pil_to_bgr(upright)
    return _ocr_page(1, bgr, cfg)
