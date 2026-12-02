"""What the model must return. Amounts are rupees exactly as printed (the model never
converts units or does arithmetic); code converts to paise and builds the bill schemas.
Every field may carry a confidence from 0 to 1."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from backend.core.money import rupees_to_paise
from backend.core.schemas.bills import ExtraCharge, FoodBill, GstInvoice, LineItem

Rupees = Decimal


class _Out(BaseModel):
    model_config = ConfigDict(extra="ignore")


class LineOut(_Out):
    description: str
    quantity: Decimal | None = Decimal(1)
    unit_price: Rupees | None = None
    amount: Rupees
    hsn: str | None = None
    gst_rate: Decimal | None = None


class ChargeOut(_Out):
    kind: Literal["surge", "rain", "small_order", "late_night", "donation", "other"] = "other"
    label: str
    amount: Rupees


class FoodOut(_Out):
    platform: str
    restaurant_name: str
    restaurant_gstin: str | None = None
    order_id: str
    bill_date: date
    items: list[LineOut]
    item_total: Rupees
    packaging_fee: Rupees = Decimal(0)
    delivery_fee: Rupees = Decimal(0)
    delivery_fee_gst: Rupees = Decimal(0)
    platform_fee: Rupees = Decimal(0)
    platform_fee_gst: Rupees = Decimal(0)
    platform_fee_inclusive: bool = False
    extra_charges: list[ChargeOut] = []
    food_gst: Rupees
    food_gst_rate: Decimal
    discount: Rupees = Decimal(0)
    coupon_code: str | None = None
    total: Rupees
    delivery_discount: Rupees = Decimal(0)
    taxes_combined: bool = False
    gst_by_operator: bool = False
    confidence: dict[str, float] = Field(default_factory=dict)


class GstOut(_Out):
    seller_name: str
    seller_gstin: str | None = None
    buyer_name: str
    buyer_gstin: str | None = None
    invoice_no: str | None = None
    invoice_date: date
    lines: list[LineOut]
    taxable_value: Rupees
    cgst: Rupees = Decimal(0)
    sgst: Rupees = Decimal(0)
    igst: Rupees = Decimal(0)
    total: Rupees
    confidence: dict[str, float] = Field(default_factory=dict)


class ClassifyOut(_Out):
    doc_type: Literal["food_delivery", "gst_invoice", "unsupported"]
    confidence: float = 0.5


def _p(value: Decimal | None) -> int:
    return rupees_to_paise(value or Decimal(0))


def _line(ln: LineOut) -> LineItem:
    return LineItem(
        description=ln.description,
        quantity=ln.quantity if ln.quantity is not None else Decimal(1),
        unit_price=_p(ln.unit_price) if ln.unit_price is not None else None,
        amount=_p(ln.amount),
        hsn=ln.hsn,
        gst_rate=ln.gst_rate,
    )


def to_food_bill(o: FoodOut) -> FoodBill:
    return FoodBill(
        platform=o.platform,
        restaurant_name=o.restaurant_name,
        restaurant_gstin=o.restaurant_gstin,
        order_id=o.order_id,
        bill_date=o.bill_date,
        items=[_line(i) for i in o.items],
        item_total=_p(o.item_total),
        packaging_fee=_p(o.packaging_fee),
        delivery_fee=_p(o.delivery_fee),
        delivery_fee_gst=_p(o.delivery_fee_gst),
        platform_fee=_p(o.platform_fee),
        platform_fee_gst=_p(o.platform_fee_gst),
        platform_fee_inclusive=o.platform_fee_inclusive,
        extra_charges=[
            ExtraCharge(kind=c.kind, label=c.label, amount=_p(c.amount)) for c in o.extra_charges
        ],
        food_gst=_p(o.food_gst),
        food_gst_rate=o.food_gst_rate,
        discount=_p(abs(o.discount)),
        coupon_code=o.coupon_code,
        total=_p(o.total),
        delivery_discount=_p(abs(o.delivery_discount)),
        taxes_combined=o.taxes_combined,
        gst_by_operator=o.gst_by_operator,
    )


def to_gst_invoice(o: GstOut) -> GstInvoice:
    return GstInvoice(
        seller_name=o.seller_name,
        seller_gstin=o.seller_gstin,
        buyer_name=o.buyer_name,
        buyer_gstin=o.buyer_gstin,
        invoice_no=o.invoice_no,
        invoice_date=o.invoice_date,
        lines=[_line(ln) for ln in o.lines],
        taxable_value=_p(o.taxable_value),
        cgst=_p(o.cgst),
        sgst=_p(o.sgst),
        igst=_p(o.igst),
        total=_p(o.total),
    )
