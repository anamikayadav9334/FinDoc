"""Find where each extracted value appears on the page, to draw its box.

The model returns values, not positions: each value is looked up in the OCR/text lines,
exactly first, then fuzzily. A value that can't be found gets no highlight.
"""

from __future__ import annotations

import re
from datetime import date
from difflib import SequenceMatcher
from typing import Any

from backend.core.money import format_inr
from backend.core.schemas.bills import FoodBill, GstInvoice

FUZZY_MIN = 0.85


def _squash(s: str) -> str:
    return re.sub(r"[\s,₹]|rs\.?|inr", "", s.casefold())


def variants(value: Any, is_money: bool) -> list[str]:
    if value is None or value == "":
        return []
    if is_money:
        return [format_inr(int(value)), f"{int(value) / 100:.2f}"]
    if isinstance(value, date):
        return [value.strftime(f) for f in ("%d/%m/%Y", "%d-%m-%Y", "%d %b %Y", "%Y-%m-%d")]
    return [str(value)]


def _best_window_ratio(target: str, text: str) -> float:
    """Best similarity between `target` and any same-length stretch of `text` (so a
    value printed after a label, like 'GSTIN 27AAP...', still matches)."""
    n = len(target)
    if len(text) <= n + 3:
        return SequenceMatcher(None, target, text).ratio()
    return max(
        SequenceMatcher(None, target, text[i : i + n]).ratio() for i in range(len(text) - n + 1)
    )


def find(value_variants: list[str], pages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Boxes ({page_no, box}) of text segments holding the value."""
    targets = [_squash(v) for v in value_variants if _squash(v)]
    if not targets:
        return []
    exact: list[dict[str, Any]] = []
    fuzzy: list[tuple[float, dict[str, Any]]] = []
    for page in pages:
        for line in page["lines"]:
            for seg in line.get("segments", [line]):
                text = _squash(seg["text"])
                if not text:
                    continue
                hit = {"page_no": page["page_no"], "box": seg["box"]}
                if any(t in text for t in targets):
                    exact.append(hit)
                    continue
                for t in targets:
                    if len(t) >= 6:
                        ratio = _best_window_ratio(t, text)
                        if ratio >= FUZZY_MIN:
                            fuzzy.append((ratio, hit))
    if exact:
        return exact
    return [max(fuzzy, key=lambda f: f[0])[1]] if fuzzy else []


MONEY_FIELDS = {
    "item_total", "packaging_fee", "delivery_fee", "delivery_fee_gst", "platform_fee",
    "platform_fee_gst", "food_gst", "discount", "total", "taxable_value", "cgst", "sgst", "igst",
}  # fmt: skip


def highlights(
    bill: FoodBill | GstInvoice, pages: list[dict[str, Any]]
) -> dict[str, list[dict[str, Any]]]:
    out: dict[str, list[dict[str, Any]]] = {}
    for name, value in bill:
        if name in (
            "doc_type",
            "items",
            "lines",
            "extra_charges",
            "platform_fee_inclusive",
            "food_gst_rate",
        ):
            continue
        if isinstance(value, int) and name in MONEY_FIELDS and value == 0:
            continue
        boxes = find(variants(value, name in MONEY_FIELDS), pages)
        if boxes:
            out[name] = boxes
    lines = bill.items if isinstance(bill, FoodBill) else bill.lines
    for i, ln in enumerate(lines):
        for key, val, money in (
            ("description", ln.description, False),
            ("amount", ln.amount, True),
        ):
            boxes = find(variants(val, money), pages)
            if boxes:
                out[f"{'items' if isinstance(bill, FoodBill) else 'lines'}.{i}.{key}"] = boxes
    return out
