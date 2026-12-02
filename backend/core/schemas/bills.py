"""Bill schemas: what the extractor must return and what labels record.

Every money field is integer paise. Rates are percentages as Decimals (5 = 5%).
Fields hold what is PRINTED on the bill, even when it is wrong; checks happen later.

Food bill arithmetic convention (used by the generator and the rules engine):
    total = item_total + packaging_fee + delivery_fee + delivery_fee_gst
            + platform_fee + platform_fee_gst + sum(extra_charges) + food_gst
            - discount - delivery_discount
    food_gst is charged on (item_total + packaging_fee).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

SCHEMA_VERSION = "1"

Paise = Annotated[int, Field(description="Amount in paise (1 rupee = 100 paise)")]
NonNegPaise = Annotated[int, Field(ge=0, description="Amount in paise, never negative")]
Rate = Annotated[Decimal, Field(ge=0, le=100, description="GST rate in percent")]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LineItem(_Strict):
    description: str
    quantity: Decimal = Decimal(1)
    unit_price: NonNegPaise | None = None
    amount: NonNegPaise
    hsn: str | None = None
    gst_rate: Rate | None = None


class ExtraCharge(_Strict):
    kind: Literal["surge", "rain", "small_order", "late_night", "donation", "other"]
    label: str
    amount: NonNegPaise


class FoodBill(_Strict):
    doc_type: Literal["food_delivery"] = "food_delivery"
    platform: str
    restaurant_name: str
    restaurant_gstin: str | None = None
    order_id: str
    bill_date: date
    items: list[LineItem]
    item_total: NonNegPaise
    packaging_fee: NonNegPaise = 0
    delivery_fee: NonNegPaise = 0
    delivery_fee_gst: NonNegPaise = 0
    platform_fee: NonNegPaise = 0
    platform_fee_gst: NonNegPaise = 0
    platform_fee_inclusive: bool = False
    extra_charges: list[ExtraCharge] = []
    food_gst: NonNegPaise
    food_gst_rate: Rate
    discount: NonNegPaise = 0
    coupon_code: str | None = None
    total: Paise
    # A waived delivery fee ("Free Delivery with Gold"): no delivery GST is due on it.
    delivery_discount: NonNegPaise = 0
    # One "Taxes" line covering GST on food AND on the fees (no separate fee GST lines).
    taxes_combined: bool = False
    # The bill says the platform pays the GST under section 9(5) (restaurant's own slip).
    gst_by_operator: bool = False


class GstInvoice(_Strict):
    doc_type: Literal["gst_invoice"] = "gst_invoice"
    seller_name: str
    seller_gstin: str | None = None
    buyer_name: str
    buyer_gstin: str | None = None
    invoice_no: str | None = None
    invoice_date: date
    lines: list[LineItem]
    taxable_value: NonNegPaise
    cgst: NonNegPaise = 0
    sgst: NonNegPaise = 0
    igst: NonNegPaise = 0
    total: Paise


Bill = Annotated[FoodBill | GstInvoice, Field(discriminator="doc_type")]
