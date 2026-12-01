"""Confirmed-bill summaries for reports, and field-level corrections. Pure logic."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any

from backend.core.schemas.bills import FoodBill, GstInvoice


@dataclass
class Summary:
    doc_type: str
    vendor: str
    platform: str | None
    order_id: str | None
    gstin: str | None
    bill_no: str | None
    bill_date: date
    subtotal: int
    fees: int
    tax: int
    discount: int
    total: int
    lines: list[tuple[str, str, int, float | None]] = field(
        default_factory=list
    )  # kind, desc, paise, rate


def summarize(bill: FoodBill | GstInvoice) -> Summary:
    if isinstance(bill, FoodBill):
        extras = sum(c.amount for c in bill.extra_charges)
        lines: list[tuple[str, str, int, float | None]] = [
            ("item", i.description, i.amount, None) for i in bill.items
        ]
        for kind, desc, amount in (
            ("packaging", "Packaging", bill.packaging_fee),
            ("delivery_fee", "Delivery fee", bill.delivery_fee),
            ("platform_fee", "Platform fee", bill.platform_fee),
            ("tax", "GST on food", bill.food_gst),
            ("tax", "GST on delivery fee", bill.delivery_fee_gst),
            ("tax", "GST on platform fee", bill.platform_fee_gst),
            ("discount", f"Discount {bill.coupon_code or ''}".strip(), -bill.discount),
        ):
            if amount:
                lines.append((kind, desc, amount, None))
        lines += [("extra", c.label, c.amount, None) for c in bill.extra_charges]
        return Summary(
            doc_type="food_delivery", vendor=bill.restaurant_name, platform=bill.platform,
            order_id=bill.order_id, gstin=bill.restaurant_gstin, bill_no=bill.order_id,
            bill_date=bill.bill_date, subtotal=bill.item_total,
            fees=bill.packaging_fee + bill.delivery_fee + bill.platform_fee + extras,
            tax=bill.food_gst + bill.delivery_fee_gst + bill.platform_fee_gst,
            discount=bill.discount, total=bill.total, lines=lines,
        )  # fmt: skip
    lines = [
        ("item", ln.description, ln.amount, float(ln.gst_rate) if ln.gst_rate is not None else None)
        for ln in bill.lines
    ]
    lines += [
        ("tax", name, amt, None)
        for name, amt in (("CGST", bill.cgst), ("SGST", bill.sgst), ("IGST", bill.igst))
        if amt
    ]
    return Summary(
        doc_type="gst_invoice", vendor=bill.seller_name, platform=None, order_id=None,
        gstin=bill.seller_gstin, bill_no=bill.invoice_no, bill_date=bill.invoice_date,
        subtotal=bill.taxable_value, fees=0, tax=bill.cgst + bill.sgst + bill.igst,
        discount=0, total=bill.total, lines=lines,
    )  # fmt: skip


def _flatten(value: Any, prefix: str = "") -> dict[str, Any]:
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for k, v in value.items():
            out |= _flatten(v, f"{prefix}{k}.")
        return out
    if isinstance(value, list):
        out = {f"{prefix}count": len(value)}
        for i, v in enumerate(value):
            out |= _flatten(v, f"{prefix}{i}.")
        return out
    return {prefix.rstrip("."): value}


def corrections(
    model_fields: dict[str, Any], user_fields: dict[str, Any]
) -> list[tuple[str, str, str]]:
    """(field path, model value, user value) for every field the user changed."""
    a, b = _flatten(model_fields), _flatten(user_fields)
    changed = []
    for key in sorted(set(a) | set(b)):
        if str(a.get(key)) != str(b.get(key)):
            changed.append(
                (
                    key,
                    "" if a.get(key) is None else str(a.get(key)),
                    "" if b.get(key) is None else str(b.get(key)),
                )
            )
    return changed


def money_value(text: str) -> int | None:
    """'₹1,234.56' -> 123456 paise (for overcharge amounts in check results)."""
    cleaned = text.replace("₹", "").replace(",", "").strip()
    try:
        return round(float(cleaned) * 100)
    except ValueError:
        return None
