"""Presidio + custom Indian recognisers.

Only our own recognisers are registered (no predefined ones: Presidio's email
recogniser calls tldextract, which may fetch a domain list from the internet).
spaCy's PERSON guesses are accepted only on lines that don't look like items, amounts
or businesses, because the small model tags dish and shop names as people.
"""

from __future__ import annotations

import logging
import re
import threading
from typing import Any

from presidio_analyzer import (
    AnalyzerEngine,
    EntityRecognizer,
    Pattern,
    PatternRecognizer,
    RecognizerRegistry,
    RecognizerResult,
)
from presidio_analyzer.nlp_engine import NlpArtifacts, NlpEngineProvider
from presidio_analyzer.predefined_recognizers import SpacyRecognizer

from backend.core.pipeline import pii_patterns as P
from backend.core.pipeline.mask import Span

logging.getLogger("presidio-analyzer").setLevel(logging.ERROR)

SPACY_MODEL = "en_core_web_sm"

ENTITY_TO_KIND = {
    "PERSON": "NAME",
    "IN_PHONE": "PHONE",
    "IN_LANDLINE": "PHONE",
    "EMAIL_ADDRESS": "EMAIL",
    "IN_UPI": "UPI",
    "IN_PAN": "PAN",
    "IN_AADHAAR": "AADHAAR",
    "CREDIT_CARD": "CARD",
    "IN_ADDRESS": "ADDRESS",
}

NAME_WORD = r"[A-Z][A-Za-z.'\-]+"
# Characters OCR commonly confuses, so "Dolivered to" or "Cust0mer" still count as labels.
_OCR_LOOKALIKES = {
    "e": "[eoc]",
    "o": "[o0e]",
    "i": "[il1|]",
    "l": "[li1|]",
    "s": "[s5]",
    "t": "[tf]",
}


def _ocr_tolerant(label: str) -> str:
    """'delivered to' -> a pattern that survives one-letter OCR swaps and lost spaces."""
    words = []
    for word in label.split():
        if len(word) < 5:  # short words ("to", "by") stay exact to avoid false matches
            words.append(re.escape(word))
        else:
            words.append(word[0] + "".join(_OCR_LOOKALIKES.get(c, re.escape(c)) for c in word[1:]))
    return r"\s*".join(words)


PERSON_LABELS = "|".join(
    [
        _ocr_tolerant(w)
        for w in (
            "delivered to",
            "delivering to",
            "deliver to",
            "customer name",
            "customer",
            "ordered by",
            "recipient",
            "consignee",
            "attention",
            "contact person",
        )
    ]  # fmt: skip
    + [r"attn", r"contact", r"name", r"ship\s*to", r"guest", r"dear", r"hi"]
)
LABELED_NAME = re.compile(
    rf"(?i:\b(?:{PERSON_LABELS}))\s*[:\-]?\s*(?P<name>{NAME_WORD}(?:[ \t]+{NAME_WORD}){{0,3}})"
)
ADDRESS_LABEL = re.compile(r"(?i)\b(?:delivery\s+)?address\s*[:\-]\s*(?P<addr>.+)$", re.M)
BUSINESS_WORDS = re.compile(
    r"(?i)\b(?:gstin|pvt|ltd|llp|limited|enterprises?|traders?|& ?co|company|store|stores|mart"
    r"|kitchen|restaurant|cafe|hotel|services|solutions|agencies|supplies|depot|house|hub|corner"
    r"|express|junction|bakery|clinic|studio|sold\s+by|from|seller|billed\s+to|bill\s+to|to:|for)\b"
)
AMOUNT = re.compile(r"\d[\d,]*\.\d{2}\b")
# "Restaurant Name: Roll Point" is a business, not a person.
BUSINESS_BEFORE_NAME_LABEL = re.compile(
    r"(?i)\b(?:restaurant|shop|store|seller|vendor|hotel|company|business|outlet|merchant|firm"
    r"|brand|product|item|dish|bank|branch|platform)(?:'s)?\s*$"
)
ADDRESS_WORDS = re.compile(
    r"(?i)\b(?:university|college|hostel|bhawan|bhavan|colony|apartments?|tower|sector|nagar|marg"
    r"|road|rd|street|st|lane|complex|phase|block|floor|flat|house|near|opp|village|district"
    r"|society|residency|enclave|layout|chowk|gali|mohalla|india)\b"
)
STATES = re.compile(
    r"(?i)\b(?:andhra\s+pradesh|arunachal\s+pradesh|assam|bihar|chhattisgarh|goa|gujarat|haryana"
    r"|himachal\s+pradesh|jharkhand|karnataka|kerala|madhya\s+pradesh|maharashtra|manipur"
    r"|meghalaya|mizoram|nagaland|odisha|punjab|rajasthan|sikkim|tamil\s+nadu|telangana|tripura"
    r"|uttar\s+pradesh|uttarakhand|west\s+bengal|delhi|jammu|kashmir|ladakh|puducherry"
    r"|chandigarh)\b"
)
STREET_WORDS = re.compile(
    r"(?i)\b(?:flat|house|road|rd|street|nagar|sector|block|lane|floor|apartment|colony)\b"
)
LABEL_LINE = re.compile(r"^[^:\n]{2,40}:\s")
NOT_NAMES = {"Order", "Invoice", "Total", "Tax", "Date", "Bill", "Item", "Qty", "Amount", "Paid"}


class _ValidatedPattern(PatternRecognizer):
    def __init__(self, entity: str, regex: re.Pattern[str], check: Any = None, score: float = 0.9):
        super().__init__(
            supported_entity=entity,
            patterns=[Pattern(entity.lower(), regex.pattern, score)],
            name=f"{entity}_pattern",
            supported_language="en",
        )
        self._check = check

    def validate_result(self, pattern_text: str) -> bool | None:
        if self._check is None:
            return None
        return bool(self._check(pattern_text))


class _LabeledNameRecognizer(EntityRecognizer):
    """High-precision names: the words right after 'Customer:', 'Delivered to:', 'Attn' ..."""

    def __init__(self) -> None:
        super().__init__(supported_entities=["PERSON"], name="LabeledName", supported_language="en")

    def load(self) -> None:
        pass

    def analyze(
        self, text: str, entities: list[str], nlp_artifacts: NlpArtifacts | None = None
    ) -> list[RecognizerResult]:
        out = []
        for m in LABELED_NAME.finditer(text):
            line_start = text.rfind("\n", 0, m.start()) + 1
            if BUSINESS_BEFORE_NAME_LABEL.search(text[line_start : m.start()]):
                continue  # "Restaurant Name:", "Shop Name:" ... label a business
            name = m.group("name")
            words = name.split()
            while words and words[-1] in NOT_NAMES:
                words.pop()
            if not words or BUSINESS_WORDS.search(" ".join(words)):
                continue
            start = m.start("name")
            end = (
                start + len(" ".join(words))
                if len(words) == len(name.split())
                else start + name.index(words[-1]) + len(words[-1])
            )
            out.append(RecognizerResult("PERSON", start, end, 0.95))
        return out


class _AddressRecognizer(EntityRecognizer):
    """Indian street addresses: 'Address: ...' lines, and comma-separated runs that
    end in a PIN code."""

    def __init__(self) -> None:
        super().__init__(
            supported_entities=["IN_ADDRESS", "PERSON"],
            name="IndianAddress",
            supported_language="en",
        )

    def load(self) -> None:
        pass

    def analyze(
        self, text: str, entities: list[str], nlp_artifacts: NlpArtifacts | None = None
    ) -> list[RecognizerResult]:
        out = []
        for m in ADDRESS_LABEL.finditer(text):
            out.append(RecognizerResult("IN_ADDRESS", m.start("addr"), m.end("addr"), 0.9))
            out += _address_continuation(text, m.start())
        for pin in P.PIN_CODE.finditer(text):
            line_start = text.rfind("\n", 0, pin.start()) + 1
            # The address starts after the last label/separator on this line.
            seg_start = line_start
            for sep in re.finditer(r"(?:[|:]|\s{3,})", text[line_start : pin.start()]):
                seg_start = line_start + sep.end()
            segment = text[seg_start : pin.end()]
            if (
                segment.count(",") >= 2
                or STREET_WORDS.search(segment)
                or (segment.count(",") >= 1 and STATES.search(segment))
            ):
                start = seg_start + (len(segment) - len(segment.lstrip()))
                out.append(RecognizerResult("IN_ADDRESS", start, pin.end(), 0.85))
                if seg_start == line_start:  # no label on the PIN line: the block wraps up
                    out += _address_block_above(text, line_start)
        return out


HEADER_LINES = 3
CONTINUATION_LINES = 3


def _is_address_fragment(line: str) -> bool:
    stripped = line.strip()
    if len(stripped) < 6 or LABEL_LINE.match(stripped) or AMOUNT.search(stripped):
        return False
    return (
        stripped.count(",") >= 1
        or bool(ADDRESS_WORDS.search(stripped))
        or bool(STATES.search(stripped))
    )


def _line_bounds(text: str, n: int, starts: list[int]) -> tuple[int, int]:
    end = text.find("\n", starts[n])
    return starts[n], len(text) if end == -1 else end


def _looks_like_business_name(line: str) -> bool:
    """'Thali House', 'Royal Handloom House Pvt Ltd': a shop's name line, not its street."""
    return bool(BUSINESS_WORDS.search(line)) and not re.search(r"[,\d]", line)


def _address_block_above(text: str, pin_line_start: int) -> list[RecognizerResult]:
    """An unlabeled address ending in a PIN ("12, Lotus Residency, / Lucknow, UP - 226010"):
    mask the address lines above it, and a bare name line sitting right on top of the
    block ("Riya Shah"), which is how restaurant slips print the customer."""
    starts = [0] + [i + 1 for i, ch in enumerate(text) if ch == "\n"]
    n = text.count("\n", 0, pin_line_start) - 1
    out = []
    while n >= 0 and text.count("\n", 0, pin_line_start) - n <= CONTINUATION_LINES:
        start, end = _line_bounds(text, n, starts)
        line = text[start:end]
        if not _is_address_fragment(line) or _looks_like_business_name(line):
            break
        lead = len(line) - len(line.lstrip())
        out.append(RecognizerResult("IN_ADDRESS", start + lead, end, 0.85))
        n -= 1
    if n >= 0:
        start, end = _line_bounds(text, n, starts)
        line = text[start:end]
        lead = len(line) - len(line.lstrip())
        name_start, name_end = start + lead, start + len(line.rstrip())
        if (
            name_end > name_start
            and re.fullmatch(rf"{NAME_WORD}(?:[ \t]+{NAME_WORD}){{1,3}}", line.strip())
            and not STATES.search(line)
            and not ADDRESS_WORDS.search(line)
            and _person_line_ok(text, name_start, name_end)
        ):
            out.append(RecognizerResult("PERSON", name_start, name_end, 0.8))
    return out


def _address_continuation(text: str, label_pos: int) -> list[RecognizerResult]:
    """Addresses wrap: mask the address-looking lines right above and below an
    'Address:' label line (OCR often puts the label on the last line of the block)."""
    starts = [0] + [i + 1 for i, ch in enumerate(text) if ch == "\n"]
    line_no = text.count("\n", 0, label_pos)
    out = []
    for step in (-1, 1):
        n = line_no + step
        while 0 <= n < len(starts) and abs(n - line_no) <= CONTINUATION_LINES:
            start = starts[n]
            end = text.find("\n", start)
            end = len(text) if end == -1 else end
            if not _is_address_fragment(text[start:end]):
                break
            lead = len(text[start:end]) - len(text[start:end].lstrip())
            out.append(RecognizerResult("IN_ADDRESS", start + lead, end, 0.85))
            n += step
    return out


def _person_line_ok(text: str, start: int, end: int) -> bool:
    """Accept a spaCy PERSON guess only where a customer's name could plausibly be:
    not an item/amount line, not a business line, not the seller's block (the bill's
    header, or right next to a GSTIN line)."""
    lines = text.split("\n")
    line_no = text.count("\n", 0, start)
    line = lines[line_no]
    words = text[start:end].split()
    if not 2 <= len(words) <= 4 or any(not re.fullmatch(NAME_WORD, w) for w in words):
        return False
    if AMOUNT.search(line) or BUSINESS_WORDS.search(line) or re.search(r"\d+\s*x\s", line):
        return False
    non_empty_before = sum(1 for ln in lines[:line_no] if ln.strip())
    if non_empty_before < HEADER_LINES:
        return False
    neighbours = lines[max(0, line_no - 1) : line_no + 3]
    return not any(re.search(r"(?i)\bGSTIN\b", ln) for ln in neighbours)


class PresidioDetector:
    def __init__(self) -> None:
        provider = NlpEngineProvider(
            nlp_configuration={
                "nlp_engine_name": "spacy",
                "models": [{"lang_code": "en", "model_name": SPACY_MODEL}],
            }
        )
        registry = RecognizerRegistry(supported_languages=["en"])
        for rec in (
            _ValidatedPattern("EMAIL_ADDRESS", P.EMAIL, score=0.95),
            _ValidatedPattern("IN_UPI", P.UPI, score=0.9),
            _ValidatedPattern("IN_PHONE", P.PHONE, score=0.85),
            _ValidatedPattern("IN_LANDLINE", P.LANDLINE, score=0.8),
            _ValidatedPattern("IN_PAN", P.PAN, score=0.9),
            _ValidatedPattern("IN_AADHAAR", P.AADHAAR, P.verhoeff_ok, score=0.9),
            _ValidatedPattern("CREDIT_CARD", P.CARD, P.luhn_ok, score=0.9),
            _LabeledNameRecognizer(),
            _AddressRecognizer(),
            SpacyRecognizer(supported_entities=["PERSON"]),
        ):
            registry.add_recognizer(rec)
        self._engine = AnalyzerEngine(
            nlp_engine=provider.create_engine(), registry=registry, supported_languages=["en"]
        )
        self._lock = threading.Lock()

    def detect(self, text: str) -> list[Span]:
        if not text.strip():
            return []
        with self._lock:
            results = self._engine.analyze(text=text, language="en", entities=list(ENTITY_TO_KIND))
        spans = []
        refs = P.order_refs(text)
        for r in results:
            if r.entity_type in ("IN_PHONE", "IN_AADHAAR", "CREDIT_CARD") and (
                P.digits(text[r.start : r.end])[-10:] in {x[-10:] for x in refs}
            ):
                continue  # an order/bill reference, not personal
            if r.entity_type == "PERSON":
                source = (r.recognition_metadata or {}).get("recognizer_name", "")
                newline = text.find("\n", r.start, r.end)
                if newline != -1:  # a name never runs onto the next line
                    r.end = newline
                if source == "SpacyRecognizer" and not _person_line_ok(text, r.start, r.end):
                    continue
            # A UPI match that is really an email's prefix is handled by overlap resolution.
            spans.append(Span(ENTITY_TO_KIND[r.entity_type], r.start, r.end, float(r.score)))
        return spans


_detector: PresidioDetector | None = None
_detector_lock = threading.Lock()


def get_detector() -> PresidioDetector:
    global _detector
    with _detector_lock:
        if _detector is None:
            _detector = PresidioDetector()
        return _detector
