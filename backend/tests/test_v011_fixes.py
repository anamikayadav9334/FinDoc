"""v0.1.1 fixes from the post-release bug audit. All data here is fake."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import select

from backend.adapters.db.models import Document, Page, utcnow
from backend.adapters.pii.presidio import get_detector
from backend.core.ask.dates import resolve
from backend.core.pipeline.mask import find_leaks
from backend.core.pipeline.pii_patterns import order_refs, redact
from backend.core.schemas import LineItem
from backend.tests.test_privacy import make, process_samples
from backend.tests.test_rules import checks, invoice
from backend.worker.housekeeping import delete_original


def masked(text: str) -> dict[str, str]:
    return {text[s.start : s.end]: s.kind for s in get_detector().detect(text)}


# ---------------------------------------------------------------- 1. phone after a platform name


def test_phone_after_platform_name_is_masked() -> None:
    text = "Help\nSwiggy: 9876543210\nTotal 120.00"
    assert masked(text).get("9876543210") == "PHONE"
    assert "9876543210" in find_leaks(text, [])
    assert order_refs(text) == set()


def test_bracketed_platform_order_id_is_still_not_a_phone() -> None:
    text = "Order from Zomato[7012345678]\nTotal 316.00"
    assert order_refs(text) == {"7012345678"}
    assert "7012345678" not in masked(text)
    assert find_leaks(text, []) == []


# ---------------------------------------------------------------- 2. unlabeled address block

SLIP = """TAX INVOICE
Roll Point Kitchen
GSTIN 09ABCDE1234F1Z5
Paneer Roll 1 x 120.00
Riya Shah
12, Lotus Residency, Sector 9,
Lucknow, Uttar Pradesh - 226010
Total 120.00"""


def test_unlabeled_customer_block_is_masked() -> None:
    m = masked(SLIP)
    assert m.get("Riya Shah") == "NAME"
    assert m.get("12, Lotus Residency, Sector 9,") == "ADDRESS"
    assert m.get("Lucknow, Uttar Pradesh - 226010") == "ADDRESS"
    assert "Roll Point Kitchen" not in m


def test_shop_name_above_its_address_is_kept() -> None:
    text = (
        "Sharma Sweets\nShop 4, Hazratganj,\nLucknow, Uttar Pradesh 226001\nGSTIN 09ABCDE1234F1Z5"
    )
    m = masked(text)
    assert "Sharma Sweets" not in m
    assert m.get("Lucknow, Uttar Pradesh 226001") == "ADDRESS"
    text = "Bill\nItems\nNotes\nThali House\n4, Mall Road,\nKanpur, Uttar Pradesh 208001"
    assert "Thali House" not in masked(text)


# ---------------------------------------------------------------- 3. landlines


@pytest.mark.parametrize("number", ["0522-2345678", "(011) 23456789", "+91 22 23456789"])
def test_landline_is_masked(number: str) -> None:
    text = f"Call us on {number} for help"
    assert masked(text).get(number) == "PHONE"
    assert find_leaks(text, []) == [number]
    assert "[PHONE]" in redact(text)


@pytest.mark.parametrize(
    "text", ["Invoice No: INV-0012-345678", "Ref 2024-000123", "HSN 9963 1234567", "Qty 10 1200000"]
)
def test_landline_pattern_leaves_invoice_numbers_alone(text: str) -> None:
    assert "PHONE" not in masked(text).values()
    assert find_leaks(text, []) == []


# ---------------------------------------------------------------- 4. one misread, one problem


def test_misread_line_amount_is_reported_once() -> None:
    misread = [
        LineItem(description="Paper", quantity=Decimal(10), unit_price=10000, amount=110000,
                 gst_rate=Decimal(18))
    ]  # fmt: skip
    c = checks(invoice(lines=misread))  # taxable 1,000, tax 180, total 1,180 are right
    assert c["line_math"].result == "fail"
    assert c["tax_math"].result == "pass"


def test_wrong_tax_still_fails_on_single_rate_invoice() -> None:
    c = checks(invoice(cgst=10000, sgst=10000, total=120000))
    assert c["tax_math"].result == "fail" and "₹180.00" in c["tax_math"].message


def test_mixed_rates_still_use_line_amounts() -> None:
    lines = [
        LineItem(description="Paper", quantity=Decimal(1), unit_price=50000, amount=50000,
                 gst_rate=Decimal(18)),
        LineItem(description="Books", quantity=Decimal(1), unit_price=50000, amount=50000,
                 gst_rate=Decimal(5)),
    ]  # fmt: skip
    ok = checks(invoice(lines=lines, cgst=5750, sgst=5750, total=111500))
    assert ok["tax_math"].result == "pass"
    bad = checks(invoice(lines=lines, cgst=9000, sgst=9000, total=118000))
    assert bad["tax_math"].result == "fail"


# ---------------------------------------------------------------- 5. shared page images


def test_page_images_shared_by_two_bills_survive_the_first_delete(tmp_path: Path) -> None:
    with make(tmp_path) as c:
        process_samples(c, 1)
        storage = c.app.state.storage  # type: ignore[attr-defined]
        sessions = c.app.state.sessions  # type: ignore[attr-defined]
        with sessions.begin() as s:
            first = s.scalars(select(Document)).one()
            cols = [col.key for col in Document.__table__.columns if col.key != "id"]
            second = Document(**{k: getattr(first, k) for k in cols})
            s.add(second)
            s.flush()
            pcols = [
                col.key for col in Page.__table__.columns if col.key not in ("id", "document_id")
            ]
            for p in s.scalars(select(Page).where(Page.document_id == first.id)).all():
                s.add(Page(document_id=second.id, **{k: getattr(p, k) for k in pcols}))
            keys = [
                k
                for (k,) in s.execute(select(Page.image_key).where(Page.document_id == first.id))
                if k
            ]
            assert keys
            first_id, second_id = first.id, second.id
        with sessions.begin() as s:
            delete_original(s, storage, s.get(Document, first_id), utcnow())
        assert all((storage.root / k).exists() for k in keys)  # the second bill still needs them
        with sessions.begin() as s:
            delete_original(s, storage, s.get(Document, second_id), utcnow())
        assert not any((storage.root / k).exists() for k in keys)


# ---------------------------------------------------------------- 6. quarters


@pytest.mark.parametrize(
    ("today", "q", "expected"),
    [
        (date(2026, 11, 15), "spend this quarter", "this quarter (2026-10-01 to 2026-12-31)"),
        (date(2026, 11, 15), "spend last quarter", "last quarter (2026-07-01 to 2026-09-30)"),
        (date(2026, 2, 10), "GST last quarter", "last quarter (2025-10-01 to 2025-12-31)"),
        (date(2026, 2, 10), "current quarter fees", "current quarter (2026-01-01 to 2026-03-31)"),
        (date(2026, 5, 31), "previous quarter", "previous quarter (2026-01-01 to 2026-03-31)"),
    ],
)
def test_quarters_are_resolved(today: date, q: str, expected: str) -> None:
    assert expected in resolve(q, today)
