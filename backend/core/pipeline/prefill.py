"""Pre-fill a bill's fields from its (masked) text with plain rules, no AI.

Used when the AI can't read a bill: the user then checks and completes a form that is
already mostly filled, instead of typing everything. Only values found next to a clear
label are filled; anything unsure stays blank. Nothing here is ever confirmed on its own.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

from backend.core.money import Paise, parse_amount

GSTIN = re.compile(r"\b\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]\b")
# One printed amount: optional currency, digits with grouping, any decimals, "/-" suffix.
AMOUNT_TOKEN = re.compile(
    r"(?<![\w.%])\(?-?\s?(?:₹|Rs\.?|INR)?\s?-?\d[\d,]*(?:\.\d+)?\)?(?:/-)?(?![\w%])", re.I
)
PERCENT = re.compile(r"(\d{1,2}(?:\.\d{1,2})?)\s?%")
FOREIGN_CURRENCY = re.compile(r"(?:[$€£¥]|\b(?:USD|EUR|GBP|AED|SGD)\b)\s?\d")
MONTH_NAMES = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
MONTHS = {m: i for i, m in enumerate(MONTH_NAMES, 1)}
TOTAL_START = re.compile(r"(?i)\s*total\b")
BUYER_LABEL = re.compile(r"(?i)\b(?:buyer|bill(?:ed)?\s+to|ship(?:ped)?\s+to|recipient|customer)\b")
DATE_PATTERNS = [
    re.compile(r"\b(?P<d>\d{1,2})[/\-.](?P<m>\d{1,2})[/\-.](?P<y>\d{4}|\d{2})\b"),
    re.compile(r"\b(?P<y>\d{4})-(?P<m>\d{2})-(?P<d>\d{2})\b"),
    re.compile(r"\b(?P<d>\d{1,2})\s?(?P<mon>[A-Za-z]{3})[a-z]*,?\s?(?P<y>\d{4})\b"),
    re.compile(r"\b(?P<mon>[A-Za-z]{3})[a-z]*\s(?P<d>\d{1,2}),?\s(?P<y>\d{4})\b"),
]
ORDER_ID = re.compile(r"(?i)\border\s*(?:id|no\.?|number|#)\s*[:#\-]?\s*([A-Z0-9][A-Z0-9\-]{4,})")
INVOICE_NO = re.compile(
    r"(?i)\b(?:invoice|inv|bill)\s*(?:no\.?|number|#)\s*[:#\-]?\s*([A-Z0-9/\-]*\d[A-Z0-9/\-]*)"
)


@dataclass
class Prefill:
    fields: dict[str, Any]
    found: list[str] = field(default_factory=list)  # field names filled from the text
    warnings: list[str] = field(default_factory=list)


def amounts_on(line: str) -> list[Paise]:
    """Money amounts on a line, left to right (percentages and bare years skipped)."""
    out = []
    line = GSTIN.sub(" ", line)  # "19KLHFT..." is an id, not 19 rupees
    for m in AMOUNT_TOKEN.finditer(line):
        token = m.group(0).strip()
        value = parse_amount(token)
        if value is None:
            continue
        digits = re.sub(r"\D", "", token)
        if re.fullmatch(r"(19|20)\d\d", digits) and "." not in token:
            continue  # a year, not money
        out.append(value)
    return out


def _last_amount(line: str) -> Paise | None:
    found = amounts_on(line)
    return abs(found[-1]) if found else None


def find_date(text: str) -> date | None:
    for pattern in DATE_PATTERNS:
        for m in pattern.finditer(text):
            g = m.groupdict()
            try:
                month = MONTHS[g["mon"][:3].lower()] if g.get("mon") else int(g["m"])
                year = int(g["y"]) + (2000 if len(g["y"]) == 2 else 0)
                return date(year, month, int(g["d"]))
            except (KeyError, ValueError):
                continue
    return None


def _rate_on(line: str) -> Decimal | None:
    m = PERCENT.search(line)
    return Decimal(m.group(1)) if m else None


def _has(line: str, *words: str) -> bool:
    return any(re.search(rf"(?i)\b{w}", line) for w in words)


def _gst_line(line: str) -> bool:
    return _has(line, "gst", "cgst", "sgst", "igst", "tax")


def prefill_food(text: str) -> Prefill:
    f: dict[str, Any] = {
        "platform": "", "restaurant_name": "", "restaurant_gstin": None, "order_id": "",
        "bill_date": None, "items": [{"description": "", "quantity": "1", "amount": 0}],
        "item_total": 0, "packaging_fee": 0, "delivery_fee": 0, "delivery_fee_gst": 0,
        "platform_fee": 0, "platform_fee_gst": 0, "platform_fee_inclusive": False,
        "extra_charges": [], "food_gst": 0, "food_gst_rate": "5", "discount": 0,
        "coupon_code": None, "total": 0,
    }  # fmt: skip
    found: set[str] = set()
    split_gst: Paise = 0
    split_rate = Decimal(0)

    def put(key: str, value: Any) -> None:
        if key not in found and value not in (None, 0):
            f[key] = value
            found.add(key)

    for line in text.splitlines():
        amount = _last_amount(line)
        if amount is None:
            continue
        low = line.lower()
        if _has(line, "delivery") and _gst_line(line) and not _has(line, "incl"):
            put("delivery_fee_gst", amount)
        elif _has(line, "platform", "convenience", "handling") and _gst_line(line):
            if _has(line, "incl"):
                put("platform_fee", amount)
                if "platform_fee" in found:
                    f["platform_fee_inclusive"] = True
            else:
                put("platform_fee_gst", amount)
        elif _has(line, "platform fee", "convenience fee", "handling fee", "platform charge"):
            put("platform_fee", amount)
        elif _has(line, "delivery"):
            put("delivery_fee", amount)
        elif _has(line, "packag", "packing", "container"):
            put("packaging_fee", amount)
        elif _has(line, "surge", "rain", "small order", "late night", "late-night"):
            kind = next(k for k, w in (("surge", "surge"), ("rain", "rain"),
                                        ("small_order", "small order"), ("late_night", "late"))
                        if w in low)  # fmt: skip
            f["extra_charges"].append({"kind": kind, "label": line.strip()[:60], "amount": amount})
            found.add("extra_charges")
        elif _has(line, "discount", "coupon", "offer", "promo", "saving"):
            put("discount", amount)
        elif _has(line, "cgst", "sgst"):
            split_gst += amount
            split_rate += _rate_on(line) or Decimal(0)
        elif _gst_line(line) and not _has(line, "total"):
            put("food_gst", amount)
            rate = _rate_on(line)
            if rate is not None and "food_gst" in found:
                f["food_gst_rate"] = str(rate)
        elif _has(line, "item total", "items total", "sub total", "subtotal", "food total"):
            put("item_total", amount)
        elif _has(
            line,
            "total paid",
            "grand total",
            "amount paid",
            "to pay",
            "net payable",
            "bill total",
            "order total",
        ) or TOTAL_START.match(line):
            put("total", amount)
    if split_gst and "food_gst" not in found:
        put("food_gst", split_gst)
        if split_rate:
            f["food_gst_rate"] = str(split_rate)
    if "food_gst" in found and f["food_gst_rate"] != "5":
        found.add("food_gst_rate")

    if m := ORDER_ID.search(text):
        put("order_id", m.group(1))
    if g := GSTIN.search(text):
        put("restaurant_gstin", g.group(0))
    if d := find_date(text):
        put("bill_date", d.isoformat())
    return Prefill(f, sorted(found), _currency_warnings(text))


def prefill_gst(text: str) -> Prefill:
    f: dict[str, Any] = {
        "seller_name": "", "seller_gstin": None, "buyer_name": "", "buyer_gstin": None,
        "invoice_no": None, "invoice_date": None,
        "lines": [{"description": "", "hsn": None, "quantity": "1", "unit_price": None,
                   "amount": 0, "gst_rate": "18"}],
        "taxable_value": 0, "cgst": 0, "sgst": 0, "igst": 0, "total": 0,
    }  # fmt: skip
    found: set[str] = set()

    def put(key: str, value: Any) -> None:
        if key not in found and value not in (None, 0):
            f[key] = value
            found.add(key)

    for line in text.splitlines():
        amount = _last_amount(line)
        if amount is None:
            continue
        if _has(line, "taxable"):
            put("taxable_value", amount)
        elif _has(line, "cgst", "sgst", "utgst", "igst") and not _has(line, "total"):
            # One line per GST rate is common (IGST @5%, IGST @18%): add them up.
            key = "cgst" if _has(line, "cgst") else "igst" if _has(line, "igst") else "sgst"
            f[key] += amount
            found.add(key)
        elif _has(
            line,
            "grand total",
            "invoice total",
            "total amount",
            "invoice value",
            "amount payable",
            "net amount",
            "total payable",
        ) or TOTAL_START.match(line):
            put("total", amount)
        elif _has(line, "sub total", "subtotal"):
            put("taxable_value", amount)

    gstins = [(m.start(), m.group(0)) for m in GSTIN.finditer(text)]
    buyer_at = re.search(
        r"(?i)\b(?:buyer|bill(?:ed)?\s+to|ship(?:ped)?\s+to|recipient|customer)\b", text
    )
    for pos, g in gstins:
        if buyer_at and pos > buyer_at.start():
            put("buyer_gstin", g)
        else:
            put("seller_gstin", g)
    if m := INVOICE_NO.search(text):
        put("invoice_no", m.group(1))
    if d := find_date(text):
        put("invoice_date", d.isoformat())
    return Prefill(f, sorted(found), _currency_warnings(text))


def _currency_warnings(text: str) -> list[str]:
    if FOREIGN_CURRENCY.search(text):
        return ["This bill may not be in rupees. FinDoc's checks are for Indian bills (₹ and GST)."]
    return []


def prefill(doc_type: str, text: str) -> Prefill:
    return prefill_food(text) if doc_type == "food_delivery" else prefill_gst(text)
