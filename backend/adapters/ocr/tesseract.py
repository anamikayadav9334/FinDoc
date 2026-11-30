"""Tesseract fallback, used only if the `tesseract` program is installed."""

from __future__ import annotations

import csv
import io
import shutil
import subprocess
from typing import Any

from backend.adapters.ocr.base import Segment


def tesseract_available() -> bool:
    return shutil.which("tesseract") is not None


class TesseractEngine:
    name = "tesseract"

    def __init__(self, timeout: float = 60) -> None:
        self.timeout = timeout

    def read(self, image_bgr: Any) -> list[Segment]:
        import cv2

        ok, png = cv2.imencode(".png", image_bgr)
        if not ok:
            return []
        proc = subprocess.run(
            ["tesseract", "stdin", "stdout", "--psm", "6", "-l", "eng", "tsv"],
            input=png.tobytes(),
            capture_output=True,
            timeout=self.timeout,
            check=True,
        )
        segments = []
        rows = csv.DictReader(io.StringIO(proc.stdout.decode("utf-8", "replace")), delimiter="\t")
        for row in rows:
            text = (row.get("text") or "").strip()
            conf = float(row.get("conf") or -1)
            if not text or conf < 0:
                continue
            x, y = int(row["left"]), int(row["top"])
            w, h = int(row["width"]), int(row["height"])
            segments.append(Segment(text, conf / 100, (x, y, x + w, y + h)))
        return segments
