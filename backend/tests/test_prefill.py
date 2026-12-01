"""Rules-only pre-fill (used when the AI can't read a bill) and real-world amount formats."""

from __future__ import annotations

from datetime import date

import pytest

from backend.core.money import parse_amount
from backend.core.pipeline.prefill import amounts_on, find_date, prefill_food, prefill_gst


@pytest.mark.parametrize(
    "text, paise",
    [
        ("₹1,234.50", 123450),
        ("Rs. 99/-", 9900),  # Indian "/-" (no paise) suffix
        ("1,23,456", 12345600),  # lakh grouping, no decimals
        ("INR 45.5", 4550),  # one decimal
        ("412", 41200),
        ("8.125", 813),  # three decimals: rounded half-up to the paisa
        ("8.124", 812),
        ("0.005", 1),
        ("(50.00)", -5000),  # accounting negative
        ("-₹25.00", -2500),
        ("- ₹ 25.00", -2500),
        ("₹-25", -2500),
        ("1.234,56", 123456),  # European grouping
        ("Rs.1,099.00", 109900),
        ("₹ 0.40", 40),  # round-off line
    ],
)
def test_parse_amount_real_world_formats(text: str, paise: int) -> None:
    assert parse_amount(text) == paise


@pytest.mark.parametrize("text", ["12.3.4", "abc", "1,2345", "", "₹"])
def test_parse_amount_rejects_unclear(text: str) -> None:
    assert parse_amount(text) is None


def test_amounts_skip_gstins_percentages_and_years() -> None:
    assert amounts_on("GSTIN: 19KLHFT8304A1ZY") == []
    assert amounts_on("CGST (2.5%)   Rs. 42.75") == [4275]
    assert amounts_on("Order placed: 25 Jul 2026") == [2500]  # day kept, year skipped
    assert amounts_on("Total paid INR 783.02") == [78302]


@pytest.mark.parametrize(
    "text, expected",
    [
        ("Date: 09/10/2026 23:30", date(2026, 10, 9)),
        ("Order placed:25Jul 2026,12:38", date(2026, 7, 25)),
        ("Invoice date 2026-03-01", date(2026, 3, 1)),
        ("Dated Mar 5, 2026", date(2026, 3, 5)),
        ("on 1-4-26", date(2026, 4, 1)),
    ],
)
def test_find_date(text: str, expected: date) -> None:
    assert find_date(text) == expected


FOOD = """TastyGo
Order #TG8647516269  09/10/2026 23:30
Customer: [NAME_1] | [PHONE_1]
Sold by: Wok Co., GSTIN 24YHSFW7454K2ZA
1 x Chole Bhature   199.00
Subtotal   INR 683.00
Taxes (GST 5% on food)   INR 34.16
Delivery charges   INR 48.00
GST on delivery (18%)   INR 8.64
Platform fee (incl. GST)   INR 8.00
Packaging charges   Rs. 20/-
Surge fee   15
Coupon discount   -₹50.00
Total paid   INR 783.02
"""


def test_prefill_food_bill() -> None:
    p = prefill_food(FOOD)
    f = p.fields
    assert f["item_total"] == 68300
    assert f["food_gst"] == 3416 and f["food_gst_rate"] == "5"
    assert f["delivery_fee"] == 4800 and f["delivery_fee_gst"] == 864
    assert f["platform_fee"] == 800 and f["platform_fee_inclusive"] is True
    assert f["packaging_fee"] == 2000
    assert f["discount"] == 5000  # stored positive
    assert f["extra_charges"] == [{"kind": "surge", "label": "Surge fee   15", "amount": 1500}]
    assert f["total"] == 78302
    assert f["order_id"] == "TG8647516269"
    assert f["restaurant_gstin"] == "24YHSFW7454K2ZA"
    assert f["bill_date"] == "2026-10-09"
    assert f["platform"] == "" and f["restaurant_name"] == ""  # unsure: left for the user
    assert p.warnings == []


def test_prefill_food_adds_cgst_and_sgst_halves() -> None:
    p = prefill_food("Item Total Rs. 1,681.00\nCGST (2.5%) Rs. 42.75\nSGST (2.5%) Rs. 42.75\n")
    assert p.fields["food_gst"] == 8550 and p.fields["food_gst_rate"] == "5.0"


GST = """Tax Invoice   Invoice No: SPM/26-27/0233   Date: 12 Oct 2026
From: Metro Stationery World LLP GSTIN 07HCYCM9721R1ZW
Bill to: Kiran Bakery GSTIN 29SYPPN1673R1ZS
Sub Total   Rs.13,674.00
IGST @5%   Rs.139.50
IGST @18%   Rs.1,959.12
Grand Total   Rs.15,772.62
"""


def test_prefill_gst_invoice_sums_tax_slabs() -> None:
    p = prefill_gst(GST)
    f = p.fields
    assert f["taxable_value"] == 1367400
    assert f["igst"] == 13950 + 195912 and f["cgst"] == 0
    assert f["total"] == 1577262
    assert f["seller_gstin"] == "07HCYCM9721R1ZW" and f["buyer_gstin"] == "29SYPPN1673R1ZS"
    assert f["invoice_no"] == "SPM/26-27/0233"
    assert f["invoice_date"] == "2026-10-12"


def test_invoice_number_needs_a_digit() -> None:
    assert prefill_gst("Invoice No: Invoice\nTotal 100.00").fields["invoice_no"] is None


def test_foreign_currency_is_flagged() -> None:
    p = prefill_food("Subtotal $12.50\nTotal $14.00")
    assert p.warnings and "rupees" in p.warnings[0]


def test_nothing_found_means_no_draft() -> None:
    p = prefill_gst("a blurry page with no labels")
    assert p.found == []
