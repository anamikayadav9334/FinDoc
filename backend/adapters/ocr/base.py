"""OCR engines behind one interface. Engines return word/phrase segments with
axis-aligned pixel boxes; grouping into lines happens in core/pipeline/read.py."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol


@dataclass(frozen=True)
class Segment:
    text: str
    confidence: float  # 0..1
    box: tuple[int, int, int, int]  # x0, y0, x1, y1 in page-image pixels

    @property
    def height(self) -> int:
        return max(1, self.box[3] - self.box[1])

    @property
    def y_center(self) -> float:
        return (self.box[1] + self.box[3]) / 2


class OcrEngine(Protocol):
    name: str

    def read(self, image_bgr: Any) -> list[Segment]: ...


def quad_to_box(quad: Any) -> tuple[int, int, int, int]:
    xs = [float(p[0]) for p in quad]
    ys = [float(p[1]) for p in quad]
    return (round(min(xs)), round(min(ys)), round(max(xs)), round(max(ys)))
