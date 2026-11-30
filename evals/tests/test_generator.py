"""Tests for the synthetic bill generator.

The oracle below re-derives every check result from the printed fields alone, independent
of how the generator injected errors. It proves the labels are right: each injected error
breaks exactly the rule it claims, and clean bills trip nothing.
"""

from __future__ import annotations

import json
import random
import statistics
from collections import Counter
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import pypdfium2 as pdfium
import pytest

from backend.core.gstin import build_gstin, state_code_of, validate_gstin
from backend.core.money import format_inr, percent_of, tax_inside_inclusive
from backend.core.schemas import FoodBill, GstInvoice
from evals.generator.__main__ import build_set
from evals.generator.build import (
    DELIVERY_GST_FROM,
    GOLDEN_PLAN,
    HOME_STATE,
    SAMPLES_PLAN,
    Doc,
    build_dataset,
    pick_smoke,
)
from evals.generator.render import render_image_pdf, render_text_pdf

TOL = 100  # ₹1 rounding tolerance, in paise


# --------------------------------------------------------------------------- oracle


def food_checks(b: FoodBill, seen_orders: set[tuple[str, str]]) -> dict[str, str]:
    base = b.item_total + b.packaging_fee
    expected_food_gst = 2 * percent_of(base, b.food_gst_rate / 2)
    expected_delivery_gst = (
        percent_of(b.delivery_fee, Decimal(18)) if b.bill_date >= DELIVERY_GST_FROM else 0
    )
    if b.platform_fee_inclusive:
        platform_ok = b.platform_fee_gst == 0
    else:
        platform_ok = abs(b.platform_fee_gst - percent_of(b.platform_fee, Decimal(18))) <= TOL
    before_discount = (
        b.item_total + b.packaging_fee + b.delivery_fee + b.delivery_fee_gst + b.platform_fee
        + b.platform_fee_gst + sum(c.amount for c in b.extra_charges) + b.food_gst
    )  # fmt: skip
    discount_missed = b.discount > 0 and abs(b.total - before_discount) <= TOL
    key = (b.platform, b.order_id)
    out = {
        "food_gst": "pass" if abs(b.food_gst - expected_food_gst) <= TOL else "fail",
        "delivery_fee_gst": "pass"
        if abs(b.delivery_fee_gst - expected_delivery_gst) <= TOL
        else "fail",
        "platform_fee_gst": "pass" if platform_ok else "fail",
        "total_math": "pass" if abs(before_discount - b.discount - b.total) <= TOL else "fail",
        "discount_applied": "fail" if discount_missed else "pass",
        "extra_charges": "warn" if b.extra_charges else "pass",
        "gstin_format": "pass"
        if b.restaurant_gstin and validate_gstin(b.restaurant_gstin).valid
        else "fail",
        "duplicate": "fail" if key in seen_orders else "pass",
    }
    seen_orders.add(key)
    return out


def gst_checks(inv: GstInvoice, history: list[GstInvoice]) -> dict[str, str]:
    seller_state = state_code_of(inv.seller_gstin)
    buyer_state = state_code_of(inv.buyer_gstin) or HOME_STATE
    if seller_state == buyer_state:
        split_ok = inv.igst == 0 and inv.cgst == inv.sgst and inv.cgst > 0
    else:
        split_ok = inv.cgst == 0 and inv.sgst == 0 and inv.igst > 0
    lines_ok = all(
        abs(int(ln.quantity * (ln.unit_price or 0)) - ln.amount) <= 1 for ln in inv.lines
    )
    lines_ok = lines_ok and sum(ln.amount for ln in inv.lines) == inv.taxable_value
    groups: dict[Decimal, int] = {}
    for ln in inv.lines:
        assert ln.gst_rate is not None
        groups[ln.gst_rate] = groups.get(ln.gst_rate, 0) + ln.amount
    expected_tax = sum(percent_of(v, r) for r, v in groups.items())
    tax = inv.cgst + inv.sgst + inv.igst
    tax_ok = abs(tax - expected_tax) <= TOL and abs(inv.taxable_value + tax - inv.total) <= TOL

    same_seller = [h for h in history if h.seller_gstin == inv.seller_gstin]
    dup = "pass"
    if inv.invoice_no and any(h.invoice_no == inv.invoice_no for h in same_seller):
        dup = "fail"
    elif any(
        h.total == inv.total and abs((h.invoice_date - inv.invoice_date).days) <= 7
        for h in same_seller
    ):
        dup = "warn"

    prior = [h for h in same_seller if h.invoice_date <= inv.invoice_date]
    outlier = "pass"
    if len(prior) >= 3 and inv.total > 3 * statistics.median(h.total for h in prior):
        outlier = "warn"
    rate_hist = "pass"
    for ln in inv.lines:
        rates = Counter(
            p.gst_rate for h in prior for p in h.lines if p.description == ln.description
        )
        if rates and rates.most_common(1)[0][0] != ln.gst_rate:
            rate_hist = "warn"

    return {
        "gstin_format": "pass"
        if inv.seller_gstin and validate_gstin(inv.seller_gstin).valid
        else "fail",
        "tax_split": "pass" if split_ok else "fail",
        "line_math": "pass" if lines_ok else "fail",
        "tax_math": "pass" if tax_ok else "fail",
        "rate_history": rate_hist,
        "required_fields": "pass" if inv.invoice_no and inv.seller_gstin else "fail",
        "duplicate": dup,
        "outlier": outlier,
    }


def run_oracle(docs: list[Doc]) -> list[tuple[Doc, dict[str, str]]]:
    seen: set[tuple[str, str]] = set()
    history: list[GstInvoice] = []
    out = []
    for d in docs:
        if isinstance(d.bill, FoodBill):
            out.append((d, food_checks(d.bill, seen)))
        else:
            out.append((d, gst_checks(d.bill, history)))
            if d.duplicate_of is None:  # duplicates are counted once
                history.append(d.bill)
    return out


@pytest.fixture(scope="module")
def golden() -> list[Doc]:
    docs = build_dataset(GOLDEN_PLAN, 20251122)
    pick_smoke(docs, 20251122)
    return docs


# --------------------------------------------------------------------------- tests


@pytest.mark.parametrize(
    ("plan", "seed"), [(GOLDEN_PLAN, 20251122), (SAMPLES_PLAN, 777), (GOLDEN_PLAN, 1)]
)
def test_oracle_agrees_with_every_label(plan: object, seed: int) -> None:
    docs = build_dataset(plan, seed)  # type: ignore[arg-type]
    mismatches = [(d.id, d.errors, exp, got) for d, got in run_oracle(docs)
                  if (exp := d.expected_checks()) != got]  # fmt: skip
    assert mismatches == []


def test_golden_composition(golden: list[Doc]) -> None:
    assert len(golden) == 300
    counts = Counter((d.doc_type, d.errors[0] if d.errors else "clean") for d in golden)
    for doc_type, plan in (("food_delivery", GOLDEN_PLAN.food), ("gst_invoice", GOLDEN_PLAN.gst)):
        for err, n in plan.items():
            assert counts[(doc_type, err)] == n, (doc_type, err)
    assert all(len(d.errors) <= 1 for d in golden)
    assert len({d.id for d in golden}) == 300


def test_dated_rule_boundary_is_covered(golden: list[Doc]) -> None:
    food_dates = {d.bill_date for d in golden if d.doc_type == "food_delivery"}
    assert DELIVERY_GST_FROM in food_dates
    assert DELIVERY_GST_FROM - timedelta(days=1) in food_dates
    assert any(d.bill_date < DELIVERY_GST_FROM for d in golden if "delivery_gst_early" in d.errors)


def test_both_tax_splits_and_missing_buyer_gstin_present(golden: list[Doc]) -> None:
    invs = [d for d in golden if isinstance(d.bill, GstInvoice) and not d.errors]
    assert any(d.ctx["intra"] for d in invs)
    assert any(not d.ctx["intra"] for d in invs)
    assert any(d.bill.buyer_gstin is None for d in invs)  # type: ignore[union-attr]


def test_duplicates_follow_their_original(golden: list[Doc]) -> None:
    order = {id(d): i for i, d in enumerate(golden)}
    dups = [d for d in golden if d.duplicate_of is not None]
    assert len(dups) == 8 + 6 + 6
    for d in dups:
        assert order[id(d.duplicate_of)] < order[id(d)]
        assert not d.duplicate_of.errors  # type: ignore[union-attr]
        assert d.render != d.duplicate_of.render  # type: ignore[union-attr]


def test_smoke_subset(golden: list[Doc]) -> None:
    smoke = [d for d in golden if d.smoke]
    assert len(smoke) == 40
    kinds = {(d.doc_type, d.errors[0] if d.errors else "clean") for d in smoke}
    expected = {("food_delivery", e) for e in GOLDEN_PLAN.food} | {
        ("gst_invoice", e) for e in GOLDEN_PLAN.gst if e not in {"outlier", "rate_history"}
    }
    assert expected <= kinds
    assert {d.render for d in smoke} == {"pdf_text", "pdf_image", "photo"}
    for d in smoke:
        if d.duplicate_of is not None:
            assert d.duplicate_of.smoke


def test_deterministic() -> None:
    a = build_dataset(SAMPLES_PLAN, 777)
    b = build_dataset(SAMPLES_PLAN, 777)
    assert [d.bill.model_dump() for d in a] == [d.bill.model_dump() for d in b]
    assert render_text_pdf(a[0]) == render_text_pdf(b[0])


def test_all_gstins_valid_except_injected(golden: list[Doc]) -> None:
    for d in golden:
        g = d.bill.restaurant_gstin if isinstance(d.bill, FoodBill) else d.bill.seller_gstin
        if "invalid_gstin" not in d.errors:
            assert g and validate_gstin(g).valid, d.id


def _pdf_text(data: bytes) -> str:
    pdf = pdfium.PdfDocument(data)
    try:
        return pdf[0].get_textpage().get_text_bounded()
    finally:
        pdf.close()


def test_text_pdf_contains_pii_and_fields(golden: list[Doc]) -> None:
    for d in [*golden[:6], *[x for x in golden if x.doc_type == "gst_invoice"][:6]]:
        text = _pdf_text(render_text_pdf(d))
        for value in d.pii.values():
            assert value in text, (d.id, value)
        assert format_inr(d.bill.total) in text


def test_image_pdf_has_no_text_layer(golden: list[Doc]) -> None:
    assert _pdf_text(render_image_pdf(render_text_pdf(golden[0]))).strip() == ""


def test_build_set_writes_valid_labels(tmp_path: Path) -> None:
    out = build_set("samples", out=tmp_path)
    manifest = json.loads((out / "manifest.json").read_text())
    assert manifest["count"] == 20
    for entry in manifest["bills"]:
        label = json.loads((out / entry["label"]).read_text())
        assert (out / label["file"]).is_file()
        assert label["is_synthetic"] is True
        model = FoodBill if label["doc_type"] == "food_delivery" else GstInvoice
        model.model_validate(label["fields"])
        if label["render"] == "photo":
            assert label["file"].endswith(".jpg") and label["render_params"]


# --------------------------------------------------------------------------- core helpers


def test_gstin_checksum() -> None:
    assert validate_gstin("27AAPFU0939F1ZV").valid
    assert not validate_gstin("27AAPFU0939F1ZA").valid
    assert "15 characters" in validate_gstin("27AAPFU0939F1Z").reason
    assert "State code" in validate_gstin("99AAPFU0939F1ZV").reason
    rng = random.Random(0)
    for _ in range(200):
        pan = (
            "".join(rng.choices("ABCDEFGHIJKLMNOPQRSTUVWXYZ", k=5)) + f"{rng.randint(1000, 9999)}X"
        )
        assert validate_gstin(build_gstin("29", pan)).valid


def test_money_helpers() -> None:
    assert format_inr(12345678) == "1,23,456.78"
    assert format_inr(5) == "0.05"
    assert format_inr(-150000) == "-1,500.00"
    assert percent_of(50, Decimal(5)) == 3  # 2.5 paise rounds half up
    assert percent_of(10000, Decimal("2.5")) == 250
    assert tax_inside_inclusive(1000, Decimal(18)) == 153
