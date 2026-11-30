"""RapidOCR (PaddleOCR models on ONNX Runtime), CPU only."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from backend.adapters.ocr.base import Segment, quad_to_box
from backend.adapters.ocr.models import EN_KEYS, EN_REC, models_present


class RapidOcrEngine:
    name = "rapidocr"

    def __init__(self, models_dir: Path | None) -> None:
        from rapidocr_onnxruntime import RapidOCR

        kwargs: dict[str, Any] = {}
        if models_dir is not None and models_present(models_dir):
            kwargs = {
                "rec_model_path": str(models_dir / EN_REC.name),
                "rec_keys_path": str(models_dir / EN_KEYS.name),
            }
            self.name = "rapidocr-en"
        self._engine = RapidOCR(**kwargs)

    def read(self, image_bgr: Any) -> list[Segment]:
        result, _elapsed = self._engine(image_bgr)
        segments = []
        for quad, text, score in result or []:
            text = str(text).strip()
            if text:
                segments.append(Segment(text, float(score), quad_to_box(quad)))
        return segments
