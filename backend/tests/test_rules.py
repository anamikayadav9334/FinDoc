"""M7: rules engine. Done when: every injected error in the golden set is caught."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import yaml

from backend.adapters.rules_files import load_all, load_ruleset
from backend.core.rules.engine import ListHistory, RulesError, parse_ruleset, run_checks
from backend.core.schemas import ExtraCharge, FoodBill, GstInvoice, LineItem
from evals.generator.build import GOLDEN_PLAN, HOME_STATE, build_dataset

REPO = Path(__file__).resolve().parents[2]
RULES = REPO / "rules"
CUTOFF = date(2025, 9, 22)
GOOD = "27AAPFU0939F1ZV"  # Maharashtra
KA = "29AAKFS4410K1ZX"  # Karnataka


def rs() -> dict[str, Any]:
    return load_all(RULES)


def checks(
    bill: FoodBill | GstInvoice, history: list[Any] | None = None, home: str = "29"
) -> dict[str, Any]:
    ruleset = rs()["food_delivery" if isinstance(bill, FoodBill) else "gst_invoice"]
    return {c.rule_id: c for c in run_checks(bill, ruleset, ListHistory(history or []), home)}


def food(**kw: Any) -> FoodBill:
    base: dict[str, Any] = dict(
        platform="QuickBite", restaurant_name="Spice Junction", restaurant_gstin=KA, order_id="QB1",
        bill_date=date(2026, 1, 3), items=[LineItem(description="Biryani", amount=32900)],
        item_total=32900, packaging_fee=2000, delivery_fee=3500, delivery_fee_gst=630,
        platform_fee=847, platform_fee_gst=152, food_gst=1746, food_gst_rate=Decimal(5),
        discount=10000, coupon_code="WELCOME100", total=0,
    )  # fmt: skip
    base.update(kw)
    b = FoodBill(**base)
    if "total" not in kw:
        b.total = (b.item_total + b.packaging_fee + b.delivery_fee + b.delivery_fee_gst + b.platform_fee
                   + b.platform_fee_gst + sum(c.amount for c in b.extra_charges) + b.food_gst - b.discount)  # fmt: skip
    return b


def invoice(**kw: Any) -> GstInvoice:
    base: dict[str, Any] = dict(
        seller_name="Metro Mart", seller_gstin=KA, buyer_name="Kiran Bakery", buyer_gstin=None,
        invoice_no="MM/25-26/0001", invoice_date=date(2026, 1, 10),
        lines=[LineItem(description="Paper", quantity=Decimal(10), unit_price=10000, amount=100000, gst_rate=Decimal(18))],
        taxable_value=100000, cgst=9000, sgst=9000, igst=0, total=118000,
    )  # fmt: skip
    base.update(kw)
    return GstInvoice(**base)


# ---------------------------------------------------------------- done-when


@pytest.mark.parametrize("seed", [20251122, 1, 7, 99])
def test_every_injected_error_caught_and_no_false_alarms(seed: int) -> None:
    rulesets = rs()
    history = ListHistory()
    missed, false_alarms, injected = [], [], 0
    for d in build_dataset(GOLDEN_PLAN, seed):
        got = {
            c.rule_id: c.result
            for c in run_checks(d.bill, rulesets[d.doc_type], history, HOME_STATE)
        }
        expected = d.expected_checks()
        for rule_id, want in expected.items():
            if want != "pass" and got[rule_id] != want:
                missed.append((d.id, d.errors, rule_id, want, got[rule_id]))
            if want == "pass" and got[rule_id] != "pass":
                false_alarms.append((d.id, rule_id, got[rule_id]))
        injected += len(d.errors)
        if d.duplicate_of is None:
            history.bills.append(d.bill)
    assert injected == 138
    assert missed == []
    assert false_alarms == []


# ---------------------------------------------------------------- dated rules


def test_delivery_fee_gst_depends_on_bill_date() -> None:
    before, on = CUTOFF - timedelta(days=1), CUTOFF
    # No GST charged: right before the cutoff, wrong from it.
    assert checks(food(bill_date=before, delivery_fee_gst=0))["delivery_fee_gst"].result == "pass"
    assert checks(food(bill_date=on, delivery_fee_gst=0))["delivery_fee_gst"].result == "fail"
    # 18% charged: wrong before, right from the cutoff.
    early = checks(food(bill_date=before, delivery_fee_gst=630))["delivery_fee_gst"]
    assert early.result == "fail" and "no GST applied" in early.message and early.rule_version == 1
    later = checks(food(bill_date=on, delivery_fee_gst=630))["delivery_fee_gst"]
    assert later.result == "pass" and later.rule_version == 2


def test_rule_versions_must_not_overlap() -> None:
    data = yaml.safe_load((RULES / "food_delivery.yaml").read_text())
    data["rules"][1]["effective_to"] = "2025-12-31"  # v1 now overlaps v2
    with pytest.raises(RulesError, match="overlap"):
        parse_ruleset(data)


def test_rules_files_valid_and_link_sources() -> None:
    for doc_type, ruleset in rs().items():
        assert ruleset.doc_type == doc_type and ruleset.file_version
        raw = yaml.safe_load((RULES / f"{doc_type}.yaml").read_text())
        assert "not tax advice" in (RULES / f"{doc_type}.yaml").read_text()
        for r in raw["rules"]:
            if r.get("params", {}).get("rate") is not None:
                assert r.get("source", "").startswith("https://"), r["id"]


def test_rules_reload_when_file_changes(tmp_path: Path) -> None:
    for name in ("food_delivery.yaml", "gst_invoice.yaml"):
        (tmp_path / name).write_text((RULES / name).read_text())
    assert load_ruleset(tmp_path, "food_delivery").for_date(CUTOFF)["food_gst"].params["rate"] == 5
    text = (
        (tmp_path / "food_delivery.yaml")
        .read_text()
        .replace("params: {rate: 5}", "params: {rate: 12}")
    )
    import os
    import time

    (tmp_path / "food_delivery.yaml").write_text(text)
    os.utime(tmp_path / "food_delivery.yaml", (time.time() + 5, time.time() + 5))
    assert load_ruleset(tmp_path, "food_delivery").for_date(CUTOFF)["food_gst"].params["rate"] == 12


# ---------------------------------------------------------------- food checks


def test_clean_food_bill_passes_everything() -> None:
    assert {k: c.result for k, c in checks(food()).items()} == dict.fromkeys(
        ["food_gst", "delivery_fee_gst", "platform_fee_gst", "total_math", "discount_applied",
         "extra_charges", "gstin_format", "duplicate"], "pass")  # fmt: skip


def test_food_gst_wrong_rate() -> None:
    c = checks(food(food_gst=6284))["food_gst"]  # 18% of 349.00
    assert c.result == "fail" and "18%" in c.message and "5%" in c.message
    assert checks(food(food_gst=1746 + 99))["food_gst"].result == "pass"  # within ₹1


def test_platform_fee_gst_twice_message_names_the_amount() -> None:
    c = checks(food(platform_fee=1000, platform_fee_inclusive=True, platform_fee_gst=153))[
        "platform_fee_gst"
    ]
    assert c.result == "fail" and "appears twice: ₹1.53 extra" in c.message
    assert "fraud" not in c.message.lower() and "please check" in c.message


def test_total_and_discount() -> None:
    b = food()
    assert checks(food(total=b.total + 2500))["total_math"].result == "fail"
    missing = checks(food(total=b.total + 10000))
    assert (
        missing["discount_applied"].result == "fail"
        and "WELCOME100" in missing["discount_applied"].message
    )
    assert missing["total_math"].result == "fail"


def test_extra_charges_are_only_flagged() -> None:
    b = food(extra_charges=[ExtraCharge(kind="rain", label="Rain fee", amount=1500)])
    c = checks(b)
    assert c["extra_charges"].result == "warn" and "Rain fee ₹15.00" in c["extra_charges"].message
    assert c["total_math"].result == "pass"


def test_food_gstin_and_duplicate() -> None:
    assert checks(food(restaurant_gstin=KA[:-1] + "A"))["gstin_format"].result == "fail"
    assert checks(food(restaurant_gstin=None))["gstin_format"].result == "warn"
    earlier = food(order_id="QB1")
    assert checks(food(order_id="QB1"), [earlier])["duplicate"].result == "fail"
    # Different order ID: always a separate order, even if everything else matches.
    assert checks(food(order_id="QB2"), [earlier])["duplicate"].result == "pass"


# ---------------------------------------------------------------- GST invoice checks


def test_clean_invoice_passes_everything() -> None:
    assert {c.result for c in checks(invoice()).values()} == {"pass"}


def test_tax_split_intra_and_inter_state() -> None:
    assert checks(invoice(cgst=0, sgst=0, igst=18000))["tax_split"].result == "fail"
    inter = dict(seller_gstin=GOOD, cgst=0, sgst=0, igst=18000)
    assert checks(invoice(**inter))["tax_split"].result == "pass"
    assert (
        checks(invoice(seller_gstin=GOOD))["tax_split"].result == "fail"
    )  # CGST/SGST across states
    # Buyer GSTIN beats the home state.
    assert (
        checks(invoice(buyer_gstin=GOOD, cgst=0, sgst=0, igst=18000))["tax_split"].result == "pass"
    )
    assert (
        checks(invoice(seller_gstin=GOOD, cgst=0, sgst=0, igst=18000), home="27")[
            "tax_split"
        ].result
        == "fail"
    )


def test_line_and_tax_math() -> None:
    bad_line = [
        LineItem(
            description="Paper",
            quantity=Decimal(10),
            unit_price=10000,
            amount=110000,
            gst_rate=Decimal(18),
        )
    ]
    c = checks(invoice(lines=bad_line, taxable_value=110000, cgst=9900, sgst=9900, total=129800))
    assert c["line_math"].result == "fail" and "Paper" in c["line_math"].message
    assert checks(invoice(cgst=6000, sgst=6000, total=112000))["tax_math"].result == "fail"
    assert checks(invoice(total=120000))["tax_math"].result == "fail"
    assert checks(invoice(total=118099))["tax_math"].result == "pass"  # rounding within ₹1


def test_required_fields_and_gstin() -> None:
    c = checks(invoice(invoice_no=None))["required_fields"]
    assert c.result == "fail" and "invoice number" in c.message
    assert checks(invoice(seller_gstin="99AAKFS4410K1ZX"))["gstin_format"].result == "fail"
    assert checks(invoice(buyer_gstin="29AAKFS4410K1ZA"))["gstin_format"].result == "fail"


def test_duplicate_and_possible_duplicate() -> None:
    first = invoice()
    assert checks(invoice(), [first])["duplicate"].result == "fail"
    near = checks(invoice(invoice_no="MM/25-26/0002", invoice_date=date(2026, 1, 15)), [first])[
        "duplicate"
    ]
    assert near.result == "warn" and "Possible duplicate" in near.message
    far = checks(invoice(invoice_no="MM/25-26/0003", invoice_date=date(2026, 1, 30)), [first])
    assert far["duplicate"].result == "pass"


def test_outlier_and_rate_history() -> None:
    history = [invoice(invoice_no=f"MM/{i}", invoice_date=date(2026, 1, i)) for i in range(1, 4)]
    big = invoice(invoice_no="MM/9", invoice_date=date(2026, 1, 20), total=500000)
    assert checks(big, history)["outlier"].result == "warn"
    assert checks(big, history[:2])["outlier"].result == "pass"  # not enough history
    five = [
        LineItem(
            description="Paper",
            quantity=Decimal(10),
            unit_price=10000,
            amount=100000,
            gst_rate=Decimal(5),
        )
    ]
    c = checks(invoice(invoice_no="MM/10", lines=five, cgst=2500, sgst=2500, total=105000), history)
    assert c["rate_history"].result == "warn" and "18%" in c["rate_history"].message
