"""Post-extraction clean-up in code (pipeline step 7): repair GSTINs, ground each field's
confidence in the bill's own text, and black out personal details on page images."""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

from backend.core.gstin import repair_gstin, validate_gstin
from backend.core.money import format_inr
from backend.core.pipeline.pii_patterns import EMAIL, PHONE, UPI
from backend.core.schemas.bills import FoodBill, GstInvoice

UNGROUNDED_CAP = 0.5  # a value we can't find in the bill's text is never trusted more
DEFAULT_CONFIDENCE = 0.9


def _squash(s: str) -> str:
    return re.sub(r"[\s,]", "", s).casefold()


def repair_gstins(bill: FoodBill | GstInvoice) -> list[str]:
    """Fix OCR look-alikes in GSTINs when the check digit confirms exactly one fix."""
    fixed = []
    fields = ["restaurant_gstin"] if isinstance(bill, FoodBill) else ["seller_gstin", "buyer_gstin"]
    for name in fields:
        value = getattr(bill, name)
        if value and not validate_gstin(value).valid:
            repaired = repair_gstin(value)
            if repaired and repaired != value:
                setattr(bill, name, repaired)
                fixed.append(name)
    return fixed


def _key_values(bill: FoodBill | GstInvoice) -> dict[str, str | None]:
    if isinstance(bill, FoodBill):
        return {
            "restaurant_gstin": bill.restaurant_gstin,
            "order_id": bill.order_id,
            "total": format_inr(bill.total),
            "item_total": format_inr(bill.item_total),
            "food_gst": format_inr(bill.food_gst) if bill.food_gst else None,
            "restaurant_name": bill.restaurant_name,
        }
    return {
        "seller_gstin": bill.seller_gstin,
        "buyer_gstin": bill.buyer_gstin,
        "invoice_no": bill.invoice_no,
        "total": format_inr(bill.total),
        "taxable_value": format_inr(bill.taxable_value),
        "seller_name": bill.seller_name,
    }


def ground_confidence(
    bill: FoodBill | GstInvoice,
    text: str,
    model_conf: dict[str, float],
    repaired: Iterable[str] = (),
) -> dict[str, float]:
    """Start from the model's confidence; cap it for key values that don't appear in the
    bill's text (OCR text, masked). Repaired GSTINs are checked against their raw form."""
    page = _squash(text)
    out: dict[str, float] = {}
    for field, value in _key_values(bill).items():
        conf = float(model_conf.get(field, DEFAULT_CONFIDENCE))
        conf = min(max(conf, 0.0), 1.0)
        if value is None:
            out[field] = conf
            continue
        found = _squash(value) in page or _squash(value.replace(",", "")) in page
        if not found and re.fullmatch(r"[\d,]+\.00", value):
            # Whole rupees are often printed without decimals ("284" for 284.00), as a
            # separate number (so "284" never matches inside "2840" or "28400").
            whole = value[:-3]
            found = any(
                re.search(rf"(?<![\d.,]){re.escape(v)}(?![\d]|[.,]\d)", text)
                for v in {whole, whole.replace(",", "")}
            )
        if not found and field == "food_gst" and isinstance(bill, FoodBill) and bill.food_gst:
            # Often printed only as CGST + SGST halves, never as one figure.
            half = format_inr(bill.food_gst // 2)
            found = _squash(half) in page
        if not found and field not in repaired:
            conf = min(conf, UNGROUNDED_CAP)
        if field in repaired:
            conf = min(conf, 0.84)  # repaired by checksum: show it for review
        out[field] = round(conf, 3)
    for field, conf in model_conf.items():
        out.setdefault(field, round(min(max(float(conf), 0.0), 1.0), 3))
    return out


def boxes_to_redact(lines: list[dict[str, Any]], personal_values: Iterable[str]) -> list[list[int]]:
    """Boxes of OCR segments holding personal data: any known value's word (3+ chars),
    or anything that looks like a phone number, email or UPI ID."""
    words = {
        w.casefold() for v in personal_values for w in re.split(r"[\s,|()]+", v) if len(w) >= 3
    }
    boxes = []
    for line in lines:
        for seg in line.get("segments", []):
            text = seg["text"]
            tokens = {t.casefold() for t in re.split(r"[\s,|():]+", text) if t}
            squashed = _squash(text)
            if (
                tokens & words
                or any(w in squashed for w in words if len(w) >= 6)
                or PHONE.search(text)
                or EMAIL.search(text)
                or UPI.search(text)
            ):
                boxes.append(seg["box"])
    return boxes


def redact_image(jpeg: bytes, boxes: list[list[int]], pad: int = 4) -> bytes:
    """Black out the given boxes on a page image."""
    import cv2
    import numpy as np

    img = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError("could not decode page image")
    h, w = img.shape[:2]
    for x0, y0, x1, y1 in boxes:
        cv2.rectangle(
            img,
            (max(x0 - pad, 0), max(y0 - pad, 0)),
            (min(x1 + pad, w - 1), min(y1 + pad, h - 1)),
            (0, 0, 0),
            thickness=-1,
        )
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 85])
    if not ok:
        raise ValueError("could not encode page image")
    return bytes(buf.tobytes())


_SECTION_9_5 = re.compile(
    r"(?i)section\s*9\s*\(\s*5\s*\)|tax(?:es)?\s+(?:to\s+be\s+)?paid\s+.*\bby\s+(?:the\s+)?e\.?c\.?o\b"
)
_LONE_TAXES = re.compile(r"(?im)^\s*taxes?\b(?!\s*(?:\(|on|&))")
_SPLIT_GST = re.compile(r"(?i)\b(?:cgst|sgst|igst|utgst|gst\s+on)\b")
_FREE_DELIVERY = re.compile(r"(?i)free\s+delivery|delivery\s+(?:discount|waived|free)")


def infer_flags(bill: FoodBill | GstInvoice, text: str) -> list[str]:
    """Safety net for flags the model may miss, read from the bill's own (masked) text."""
    if not isinstance(bill, FoodBill):
        return []
    set_ = []
    if not bill.gst_by_operator and bill.food_gst == 0 and _SECTION_9_5.search(text):
        bill.gst_by_operator = True
        set_.append("gst_by_operator")
    if not bill.taxes_combined and _LONE_TAXES.search(text) and not _SPLIT_GST.search(text):
        bill.taxes_combined = True
        set_.append("taxes_combined")
    if (
        not bill.delivery_discount
        and bill.discount
        and bill.discount == bill.delivery_fee
        and _FREE_DELIVERY.search(text)
    ):
        bill.delivery_discount, bill.discount = bill.discount, 0
        if bill.coupon_code and _FREE_DELIVERY.search(bill.coupon_code):
            bill.coupon_code = None
        set_.append("delivery_discount")
    return set_
