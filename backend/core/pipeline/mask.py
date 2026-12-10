"""Masking (pipeline step 5): replace personal data with placeholders like [PHONE_1].

Pure logic. Detection comes from a `PiiDetector` (Presidio adapter); this module
resolves overlaps, numbers placeholders consistently across a bill's pages, masks every
other occurrence of each value, and checks outgoing text for leaks.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Protocol

from backend.core.pipeline.pii_patterns import (
    EMAIL,
    LANDLINE,
    PHONE,
    UPI,
    digits,
    order_refs,
)

KINDS = ("NAME", "PHONE", "EMAIL", "ADDRESS", "UPI", "PAN", "AADHAAR", "CARD")
MIN_PROPAGATE_LEN = 4


@dataclass(frozen=True)
class Span:
    kind: str
    start: int
    end: int
    score: float = 1.0


class PiiDetector(Protocol):
    def detect(self, text: str) -> list[Span]: ...


@dataclass
class MaskResult:
    pages: list[str]
    vault: dict[str, tuple[str, str]] = field(default_factory=dict)  # placeholder -> (kind, value)

    @property
    def values(self) -> list[str]:
        return [v for _, v in self.vault.values()]


def resolve_overlaps(spans: Iterable[Span]) -> list[Span]:
    """Keep non-overlapping spans, preferring longer then higher-scoring ones."""
    chosen: list[Span] = []
    for s in sorted(spans, key=lambda s: (-(s.end - s.start), -s.score, s.start)):
        if all(s.end <= c.start or s.start >= c.end for c in chosen):
            chosen.append(s)
    return sorted(chosen, key=lambda s: s.start)


def _norm(value: str) -> str:
    return " ".join(value.split()).casefold()


def _flexible(value: str) -> re.Pattern[str]:
    """Match `value` with any whitespace between its words, case-insensitively."""
    words = [re.escape(w) for w in value.split()]
    return re.compile(r"(?<![A-Za-z0-9])" + r"\s*".join(words) + r"(?![A-Za-z0-9])", re.IGNORECASE)


def mask_pages(texts: list[str], detector: PiiDetector) -> MaskResult:
    """Mask every page of one bill. The same value gets the same placeholder everywhere."""
    found: list[list[Span]] = [resolve_overlaps(detector.detect(t)) for t in texts]

    placeholders: dict[tuple[str, str], str] = {}
    counters: dict[str, int] = {}
    result = MaskResult(pages=[])

    def placeholder_for(kind: str, value: str) -> str:
        key = (kind, _norm(value))
        if key not in placeholders:
            counters[kind] = counters.get(kind, 0) + 1
            ph = f"[{kind}_{counters[kind]}]"
            placeholders[key] = ph
            result.vault[ph] = (kind, " ".join(value.split()))
        return placeholders[key]

    # 1. Detected spans.
    for text, spans in zip(texts, found, strict=True):
        for s in spans:
            placeholder_for(s.kind, text[s.start : s.end])

    # 2. Mask detected spans, then every other occurrence of each value (longest first).
    propagate = sorted(
        (
            (ph, kind, value)
            for ph, (kind, value) in result.vault.items()
            if len(value) >= MIN_PROPAGATE_LEN
        ),
        key=lambda item: -len(item[2]),
    )
    for text, spans in zip(texts, found, strict=True):
        out: list[str] = []
        pos = 0
        for s in spans:
            out.append(text[pos : s.start])
            out.append(placeholder_for(s.kind, text[s.start : s.end]))
            pos = s.end
        out.append(text[pos:])
        masked = "".join(out)
        for ph, _kind, value in propagate:
            masked = _flexible(value).sub(ph, masked)
        result.pages.append(masked)
    return result


def find_leaks(text: str, known_values: Iterable[str]) -> list[str]:
    """Last check before text leaves the machine: known personal values, or anything that
    still looks like a phone number, email or UPI handle. Returns what was found."""
    leaks = []
    squashed = "".join(text.split()).casefold()
    for value in known_values:
        v = "".join(value.split()).casefold()
        if len(v) >= MIN_PROPAGATE_LEN and v in squashed:
            leaks.append(value)
    refs = order_refs(text)
    for pattern in (EMAIL, UPI, PHONE, LANDLINE):
        leaks += [
            m.group(0)
            for m in pattern.finditer(text)
            if not (pattern is PHONE and digits(m.group(0))[-10:] in {r[-10:] for r in refs})
        ]
    return leaks
