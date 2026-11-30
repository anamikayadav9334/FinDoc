"""Classify a bill from its masked text (pipeline step 6). Strong signals first; only
unclear bills go to a model."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

DocType = Literal["food_delivery", "gst_invoice", "unsupported"]

FOOD_SIGNALS = {
    r"\bswiggy\b": 3,
    r"\bzomato\b": 3,
    r"\border\s*(?:id|#|no)": 2,
    r"delivery\s*(?:partner\s*)?(?:fee|charges?)": 2,
    r"platform\s*fee": 2,
    r"(?:restaurant\s*)?packaging": 1,
    r"\bitem\s*total\b": 2,
    r"\btotal\s*paid\b": 1,
    r"\bdelivered\s*to\b": 2,
    r"\border\s*summary\b": 1,
    r"\brestaurant\b": 1,
    r"\bcoupon\b": 1,
}
GST_SIGNALS = {
    r"\btax\s*invoice\b": 3,
    r"\binvoice\s*(?:no|number|#)": 2,
    r"\bbill\s*no\b": 1,
    r"\bhsn\b|\bsac\b": 2,
    r"\btaxable\s*(?:value|amount|amt)\b": 2,
    r"\bigst\b": 1,
    r"\bplace\s*of\s*supply\b": 2,
    r"\bbill(?:ed)?\s*to\b": 1,
    r"\bauthori[sz]ed\s*signatory\b": 2,
    r"\bbuyer\b": 1,
}
GSTIN_ANY = re.compile(r"\b\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]\b")
MIN_SCORE = 4
MIN_MARGIN = 3


@dataclass(frozen=True)
class RuleDecision:
    doc_type: DocType | None  # None: not sure, ask a model
    food_score: int
    gst_score: int


def _score(text: str, signals: dict[str, int]) -> int:
    return sum(w for pattern, w in signals.items() if re.search(pattern, text, re.I))


def classify_rules(text: str) -> RuleDecision:
    food, gst = _score(text, FOOD_SIGNALS), _score(text, GST_SIGNALS)
    if GSTIN_ANY.search(text):
        gst += 1
    if max(food, gst) < 2:
        return RuleDecision("unsupported", food, gst)
    if food >= MIN_SCORE and food - gst >= MIN_MARGIN:
        return RuleDecision("food_delivery", food, gst)
    if gst >= MIN_SCORE and gst - food >= MIN_MARGIN:
        return RuleDecision("gst_invoice", food, gst)
    return RuleDecision(None, food, gst)
