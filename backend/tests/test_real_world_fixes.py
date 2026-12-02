"""Fixes found by testing a real Zomato order summary (2026-12-02). All data here is fake,
in the same shapes as that bill: combined "Taxes" line, Gold free delivery, donation,
section 9(5) restaurant slip, order ID shaped like a phone number, wrapped address."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.adapters.pii.presidio import get_detector
from backend.adapters.rules_files import load_all
from backend.api.app import create_app
from backend.core.pipeline.extract import infer_flags
from backend.core.pipeline.mask import find_leaks, mask_pages
from backend.core.pipeline.pii_patterns import order_refs
from backend.core.rules.engine import ListHistory, run_checks
from backend.core.schemas import ExtraCharge, FoodBill, LineItem
from backend.tests.test_jobs import make_settings, worker
from backend.tests.test_read import MODELS
from backend.worker.pipeline import is_temporary

REPO = Path(__file__).resolve().parents[2]

ZOMATO_LIKE = """Zomato Food Order: Summary and Receipt
Order ID:   7012345678
Order Time:   14 November 2026, 07:30 PM
Customer Name:   Riya Shah
,Block C, Lotus Residency, Near City Mall,
Sector 9, Lucknow, Uttar Pradesh, India,,
Delivery Address:   Gomti Nagar, Lucknow
Restaurant Name:   Roll Point
Restaurant Address:   22, Market Lane, Hazratganj, Lucknow
Delivery partner's Name:   Aman Verma
Item   Quantity   Unit Price Total Price
Paneer Roll   2   150   300
Taxes   17.70
Delivery charge subtotal   20
Donate 1 to Feeding India   1
Platform fee   15.00
Free Delivery with Gold   (20)
Total   333.70"""


def check(bill: FoodBill) -> dict[str, Any]:
    rs = load_all(REPO / "rules")["food_delivery"]
    return {c.rule_id: c for c in run_checks(bill, rs, ListHistory(), "29")}


def zomato_bill(**kw: Any) -> FoodBill:
    base: dict[str, Any] = dict(
        platform="Zomato", restaurant_name="Roll Point", order_id="7012345678",
        bill_date=date(2026, 11, 14), items=[LineItem(description="Paneer Roll", quantity=Decimal(2), unit_price=15000, amount=30000)],
        item_total=30000, delivery_fee=2000, platform_fee=1500,
        extra_charges=[ExtraCharge(kind="donation", label="Donate to Feeding India", amount=100)],
        food_gst=1770, food_gst_rate=Decimal(5), delivery_discount=2000, taxes_combined=True, total=33370,
    )  # fmt: skip
    base.update(kw)
    return FoodBill(**base)


# ---------------------------------------------------------------- fix 4 + masking found on the real bill


def test_order_id_shaped_like_a_phone_is_kept() -> None:
    masked = mask_pages([ZOMATO_LIKE], get_detector()).pages[0]
    assert "Order ID:   7012345678" in masked
    assert "7012345678" in order_refs(ZOMATO_LIKE)
    assert find_leaks(masked, []) == []  # the leak check agrees it's not a phone


def test_real_phone_still_masked_next_to_an_order_id() -> None:
    text = "Order ID: 7012345678\nCustomer: Riya Shah | +91 98765 43210"
    masked = mask_pages([text], get_detector()).pages[0]
    assert "7012345678" in masked and "98765" not in masked
    assert find_leaks("Order ID: 7012345678 call 9876543210", []) == ["9876543210"]


def test_wrapped_delivery_address_is_fully_masked() -> None:
    masked = mask_pages([ZOMATO_LIKE], get_detector()).pages[0]
    for part in ("Lotus Residency", "City Mall", "Sector 9", "Gomti Nagar", "Market Lane"):
        assert part not in masked, part


def test_restaurant_name_label_is_not_a_person() -> None:
    res = mask_pages([ZOMATO_LIKE], get_detector())
    masked = res.pages[0]
    assert "Restaurant Name:   Roll Point" in masked
    assert "Riya Shah" not in masked and "Aman Verma" not in masked  # customer + delivery partner
    assert "\nItem   Quantity" in masked  # a name never swallows the next line


# ---------------------------------------------------------------- fix 3: GST logic


def test_combined_taxes_with_gold_free_delivery_pass() -> None:
    # Taxes 17.70 = 5% of 300 (15.00) + 18% of platform fee 15.00 (2.70); delivery waived.
    c = check(zomato_bill())
    # Only a note: Zomato's summary doesn't print the restaurant's GSTIN.
    assert {k: v.result for k, v in c.items() if v.result != "pass"} == {"gstin_format": "warn"}
    assert "match 5% on food (₹15.00) + GST on the platform fee (₹2.70)" in c["food_gst"].message
    assert "Donation of ₹1.00" in c["extra_charges"].message


def test_combined_taxes_that_dont_add_up_are_flagged() -> None:
    c = check(zomato_bill(food_gst=2500, total=34100))
    assert c["food_gst"].result == "fail" and "don't match" in c["food_gst"].message


def test_waived_delivery_owes_no_delivery_gst() -> None:
    bill = zomato_bill(taxes_combined=False, food_gst=1500, platform_fee_gst=270, total=33370)
    c = check(bill)
    assert c["delivery_fee_gst"].result == "pass" and "waived" in c["delivery_fee_gst"].message
    assert c["total_math"].result == "pass"
    assert check(zomato_bill(delivery_discount=0))["total_math"].result == "fail"


def test_section_9_5_slip_without_gst_passes() -> None:
    slip = FoodBill(
        platform="Zomato", restaurant_name="Roll Point", order_id="7012345678", bill_date=date(2026, 11, 14),
        items=[LineItem(description="Paneer Roll", quantity=Decimal(2), amount=30000)], item_total=30000,
        food_gst=0, food_gst_rate=Decimal(5), total=30000, gst_by_operator=True,
    )  # fmt: skip
    c = check(slip)
    assert c["food_gst"].result == "pass" and "section 9(5)" in c["food_gst"].message
    assert check(slip.model_copy(update={"gst_by_operator": False}))["food_gst"].result == "fail"


def test_flags_are_read_from_the_bill_text_when_the_model_misses_them() -> None:
    bill = zomato_bill(
        taxes_combined=False,
        delivery_discount=0,
        discount=2000,
        coupon_code="Free Delivery with Gold",
    )
    assert set(infer_flags(bill, ZOMATO_LIKE)) == {"taxes_combined", "delivery_discount"}
    assert bill.delivery_discount == 2000 and bill.discount == 0 and bill.coupon_code is None
    slip = zomato_bill(taxes_combined=False, delivery_discount=0, food_gst=0)
    assert "gst_by_operator" in infer_flags(
        slip, "Grand Total 300.00\nTax to be paid under section 9(5) by Eco"
    )


def test_existing_cgst_sgst_bills_are_not_marked_combined() -> None:
    bill = zomato_bill(taxes_combined=False)
    assert "taxes_combined" not in infer_flags(
        bill, "Item Total 300.00\nCGST (2.5%) 7.50\nSGST (2.5%) 7.50"
    )


# ---------------------------------------------------------------- fix 2: AI outages


@pytest.mark.parametrize(
    ("reasons", "temporary"),
    [
        (["tier 2 (g): ServiceUnavailableError (HTTP 503)"], True),
        (["tier 2 (g): RateLimitError (HTTP 429)"], True),
        (["tier 2 (g): Timeout (HTTP 408)", "tier 3 (s): skipped after repeated failures"], True),
        ([], True),  # no model reachable at all (e.g. Ollama not running)
        (["tier 2 (g): invalid output: not JSON"], False),
        (["tier 2 (g): Real bills are never sent to a free AI service."], False),
    ],
)
def test_temporary_vs_real_ai_failures(reasons: list[str], temporary: bool) -> None:
    assert is_temporary(reasons) is temporary


@pytest.mark.full_pipeline
def test_try_the_ai_again(tmp_path: Path) -> None:
    from backend.tests.test_extract import LabelModel

    settings = make_settings(
        tmp_path,
        findoc_mode="demo",
        ocr_models_dir=MODELS,
        gemini_api_key="k",
        ai_retry_delays_s=[],
    )
    with TestClient(create_app(settings, frontend_dist=tmp_path / "none")) as c:

        def down(**kw: Any) -> Any:
            raise ConnectionError("offline")

        c.app.state.llm.transport = down  # type: ignore[attr-defined]
        sid = c.get("/api/samples").json()[0]["id"]
        doc_id = c.post(f"/api/samples/{sid}/process").json()["id"]
        worker(c).run_pending()
        assert c.get(f"/api/documents/{doc_id}").json()["status"] == "needs_manual"
        c.app.state.llm.transport = LabelModel()  # type: ignore[attr-defined]  # AI is back
        assert c.post(f"/api/documents/{doc_id}/retry-ai").status_code == 200
        worker(c).run_pending()
        assert c.get(f"/api/documents/{doc_id}").json()["status"] in ("ready", "needs_review")
        assert c.post(f"/api/documents/{doc_id}/retry-ai").status_code == 409  # already read
        res = c.post("/api/documents/bulk-retry-ai", json={"ids": [doc_id, 9999]}).json()
        assert res == {"queued": [], "skipped": [doc_id, 9999]}


def test_whole_rupee_amounts_printed_without_decimals_are_found() -> None:
    from backend.core.pipeline.extract import ground_confidence

    bill = zomato_bill()
    conf = ground_confidence(bill, ZOMATO_LIKE, {"item_total": 0.95, "total": 0.99})
    assert conf["item_total"] == 0.95  # "300" printed for ₹300.00
    other = ground_confidence(bill, "Paneer Roll 2 150 3000\nTotal 333.70", {"item_total": 0.95})
    assert other["item_total"] == 0.5  # "300" only inside "3000": not found
