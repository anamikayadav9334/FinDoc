"""Turn text segments (from a PDF text layer or OCR) into ordered lines and page text,
and decide whether a page is a `hard_scan`. Pure logic."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal, Protocol

TextSource = Literal["pdf_text", "ocr"]

MIN_TEXT_LAYER_CHARS = 20  # fewer letters/digits than this: treat the PDF page as an image
MIN_OCR_CHARS = 30
WIDE_GAP_FACTOR = 1.5  # gap wider than this x line height -> column break


class SegmentLike(Protocol):
    @property
    def text(self) -> str: ...
    @property
    def confidence(self) -> float: ...
    @property
    def box(self) -> tuple[int, int, int, int]: ...


@dataclass
class Line:
    segments: list[Any]

    @property
    def box(self) -> tuple[int, int, int, int]:
        return (
            min(s.box[0] for s in self.segments),
            min(s.box[1] for s in self.segments),
            max(s.box[2] for s in self.segments),
            max(s.box[3] for s in self.segments),
        )

    @property
    def height(self) -> float:
        return float(sum(s.box[3] - s.box[1] for s in self.segments) / len(self.segments))

    @property
    def text(self) -> str:
        parts: list[str] = []
        prev: Any = None
        for s in sorted(self.segments, key=lambda s: s.box[0]):
            if prev is not None:
                gap = s.box[0] - prev.box[2]
                parts.append("   " if gap > WIDE_GAP_FACTOR * self.height else " ")
            parts.append(s.text)
            prev = s
        return "".join(parts)

    @property
    def confidence(self) -> float:
        return float(weighted_confidence(self.segments))

    def as_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "conf": round(self.confidence, 3),
            "box": list(self.box),
            "segments": [
                {"text": s.text, "conf": round(s.confidence, 3), "box": list(s.box)}
                for s in sorted(self.segments, key=lambda s: s.box[0])
            ],
        }


def _vertical_overlap(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> float:
    top, bottom = max(a[1], b[1]), min(a[3], b[3])
    shorter = max(1, min(a[3] - a[1], b[3] - b[1]))
    return max(0, bottom - top) / shorter


def group_lines(segments: list[Any]) -> list[Line]:
    """Merge segments sharing a baseline (e.g. a label and its amount) into one line."""
    lines: list[Line] = []
    for seg in sorted(segments, key=lambda s: ((s.box[1] + s.box[3]) / 2, s.box[0])):
        best, best_overlap = None, 0.5
        for line in lines[-4:]:  # only recent lines can share this baseline
            overlap = _vertical_overlap(line.box, seg.box)
            if overlap > best_overlap:
                best, best_overlap = line, overlap
        if best is None:
            lines.append(Line([seg]))
        else:
            best.segments.append(seg)
    return sorted(lines, key=lambda ln: (ln.box[1], ln.box[0]))


def weighted_confidence(segments: list[Any]) -> float:
    total = sum(len(s.text) for s in segments)
    if total == 0:
        return 0.0
    return float(sum(s.confidence * len(s.text) for s in segments) / total)


def alnum_count(text: str) -> int:
    return sum(ch.isalnum() for ch in text)


def has_text_layer(text: str) -> bool:
    return alnum_count(text) >= MIN_TEXT_LAYER_CHARS


def is_hard_scan(source: TextSource, text: str, confidence: float | None, threshold: float) -> bool:
    if source == "pdf_text":
        return False
    return confidence is None or confidence < threshold or alnum_count(text) < MIN_OCR_CHARS


def page_text(lines: list[Line]) -> str:
    return "\n".join(line.text for line in lines)
