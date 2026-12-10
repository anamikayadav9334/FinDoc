"""GST tax invoice checks. Wording says "possible error, please check", never "fraud"."""

from __future__ import annotations

import statistics
from collections import Counter
from decimal import Decimal

from backend.core.gstin import STATE_CODES, state_code_of, validate_gstin
from backend.core.money import percent_of
from backend.core.rules.engine import CheckResult, Context, RuleDef, check, result
from backend.core.rules.food import PLEASE_CHECK, pct, rs
from backend.core.schemas.bills import GstInvoice

DT = "gst_invoice"


def _earlier(b: GstInvoice, ctx: Context) -> list[GstInvoice]:
    return [
        h
        for h in ctx.history.invoices(b.seller_gstin, b.seller_name)
        if h.invoice_date <= b.invoice_date
    ]


@check(DT, "gstin_format")
def gstin_format(b: GstInvoice, rule: RuleDef, ctx: Context) -> CheckResult:
    if not b.seller_gstin:
        return result(rule, "fail", f"No seller GSTIN on this invoice. {PLEASE_CHECK}")
    problems = []
    for who, value in (("Seller", b.seller_gstin), ("Buyer", b.buyer_gstin)):
        if value:
            v = validate_gstin(value)
            if not v.valid:
                problems.append(f"{who} GSTIN {value}: {v.reason}")
    if problems:
        return result(rule, "fail", f"{' '.join(problems)} {PLEASE_CHECK}", "", b.seller_gstin)
    return result(rule, "pass", "GSTINs are valid.", "", b.seller_gstin)


@check(DT, "tax_split")
def tax_split(b: GstInvoice, rule: RuleDef, ctx: Context) -> CheckResult:
    seller = state_code_of(b.seller_gstin)
    if seller is None:
        return result(rule, "pass", "Not checked: the seller's state can't be read from its GSTIN.")
    buyer = state_code_of(b.buyer_gstin) or ctx.home_state
    where = f"{STATE_CODES.get(seller, seller)} to {STATE_CODES.get(buyer, buyer)}"
    if seller == buyer:
        if b.igst == 0 and b.cgst == b.sgst and b.cgst > 0:
            return result(rule, "pass", f"Intra-state supply ({where}): CGST and SGST charged.")
        msg = (
            f"Seller and buyer are in the same state ({STATE_CODES.get(seller, seller)}), "
            "so CGST + SGST "
            f"should be charged, not IGST. {PLEASE_CHECK}"
        )
        return result(rule, "fail", msg, "CGST + SGST", "IGST" if b.igst else "unequal CGST/SGST")
    if b.cgst == 0 and b.sgst == 0 and b.igst > 0:
        return result(rule, "pass", f"Inter-state supply ({where}): IGST charged.")
    msg = (
        f"This is an inter-state supply ({where}), so IGST should be charged, "
        f"not CGST + SGST. {PLEASE_CHECK}"
    )
    return result(rule, "fail", msg, "IGST", "CGST + SGST")


@check(DT, "line_math")
def line_math(b: GstInvoice, rule: RuleDef, ctx: Context) -> CheckResult:
    for ln in b.lines:
        if ln.unit_price is None:
            continue
        expected = int((ln.quantity * ln.unit_price).to_integral_value())
        if abs(expected - ln.amount) > ctx.tolerance:
            msg = (
                f"Line '{ln.description}': {ln.quantity.normalize():f} × {rs(ln.unit_price)} = "
                f"{rs(expected)}, but the invoice shows {rs(ln.amount)}. {PLEASE_CHECK}"
            )
            return result(rule, "fail", msg, rs(expected), rs(ln.amount))
    lines_total = sum(ln.amount for ln in b.lines)
    if b.lines and abs(lines_total - b.taxable_value) > ctx.tolerance:
        msg = (
            f"The lines add up to {rs(lines_total)}, but the taxable value is "
            f"{rs(b.taxable_value)}. {PLEASE_CHECK}"
        )
        return result(rule, "fail", msg, rs(lines_total), rs(b.taxable_value))
    return result(rule, "pass", "Line amounts add up.")


@check(DT, "tax_math")
def tax_math(b: GstInvoice, rule: RuleDef, ctx: Context) -> CheckResult:
    tax = b.cgst + b.sgst + b.igst
    groups: dict[Decimal, int] = {}
    for ln in b.lines:
        if ln.gst_rate is not None:
            groups[ln.gst_rate] = groups.get(ln.gst_rate, 0) + ln.amount
    if groups:
        expected_tax = sum(percent_of(v, r) for r, v in groups.items())
        if len(groups) == 1 and abs(tax - expected_tax) > ctx.tolerance:
            # One rate: the printed taxable value is a second base. When it fits, a wrong
            # line amount is line_math's problem; reporting it here too counts it twice.
            expected_tax = percent_of(b.taxable_value, next(iter(groups)))
        if abs(tax - expected_tax) > ctx.tolerance:
            rates = ", ".join(pct(r) for r in sorted(groups))
            msg = (
                f"Tax should be {rs(expected_tax)} at {rates}, but the invoice charges {rs(tax)} "
                f"({rs(abs(tax - expected_tax))} {'more' if tax > expected_tax else 'less'}). "
                f"{PLEASE_CHECK}"
            )
            return result(rule, "fail", msg, rs(expected_tax), rs(tax))
    expected_total = b.taxable_value + tax
    if abs(b.total - expected_total) > ctx.tolerance:
        msg = (
            f"Taxable value + tax = {rs(expected_total)}, but the invoice total is "
            f"{rs(b.total)}. {PLEASE_CHECK}"
        )
        return result(rule, "fail", msg, rs(expected_total), rs(b.total))
    return result(rule, "pass", "Tax and total add up.", rs(expected_total), rs(b.total))


@check(DT, "rate_history")
def rate_history(b: GstInvoice, rule: RuleDef, ctx: Context) -> CheckResult:
    earlier = _earlier(b, ctx)
    for ln in b.lines:
        rates = Counter(
            p.gst_rate for h in earlier for p in h.lines if p.description == ln.description
        )
        if rates and ln.gst_rate is not None:
            usual = rates.most_common(1)[0][0]
            if usual is not None and usual != ln.gst_rate:
                msg = (
                    f"'{ln.description}' is charged {pct(ln.gst_rate)} GST here, "
                    f"but {pct(usual)} on "
                    f"this vendor's earlier bills. {PLEASE_CHECK}"
                )
                return result(rule, "warn", msg, pct(usual), pct(ln.gst_rate))
    return result(rule, "pass", "GST rates match this vendor's earlier bills.")


@check(DT, "required_fields")
def required_fields(b: GstInvoice, rule: RuleDef, ctx: Context) -> CheckResult:
    missing = [
        name
        for name, v in (("invoice number", b.invoice_no), ("seller GSTIN", b.seller_gstin))
        if not v
    ]
    if missing:
        return result(
            rule,
            "fail",
            f"Missing {' and '.join(missing)}. A valid tax invoice needs it. {PLEASE_CHECK}",
        )
    return result(rule, "pass", "Invoice number, date and seller GSTIN are present.")


@check(DT, "duplicate")
def duplicate(b: GstInvoice, rule: RuleDef, ctx: Context) -> CheckResult:
    near_days = int(rule.params.get("near_days", 7))
    same_seller = ctx.history.invoices(b.seller_gstin, b.seller_name)
    if b.invoice_no and any(h.invoice_no == b.invoice_no for h in same_seller):
        msg = f"Invoice {b.invoice_no} from {b.seller_name} was already added. It is counted once."
        return result(rule, "fail", msg, "", b.invoice_no)
    for h in same_seller:
        if h.total == b.total and abs((h.invoice_date - b.invoice_date).days) <= near_days:
            msg = (
                f"Possible duplicate: {b.seller_name} billed the same {rs(b.total)} on "
                f"{h.invoice_date:%d %b %Y} (invoice {h.invoice_no}). "
                "Both count unless you mark them the same."
            )
            return result(rule, "warn", msg, "", rs(b.total))
    return result(rule, "pass", "Not a duplicate.")


@check(DT, "outlier")
def outlier(b: GstInvoice, rule: RuleDef, ctx: Context) -> CheckResult:
    factor = float(rule.params.get("factor", 3))
    min_history = int(rule.params.get("min_history", 3))
    earlier = _earlier(b, ctx)
    if len(earlier) < min_history:
        return result(rule, "pass", "Not enough earlier bills from this vendor to compare.")
    usual = statistics.median(h.total for h in earlier)
    if b.total > factor * usual:
        msg = (
            f"{rs(b.total)} is far above this vendor's usual amount (median {rs(int(usual))} over "
            f"{len(earlier)} bills). {PLEASE_CHECK}"
        )
        return result(rule, "warn", msg, f"≤ {rs(int(factor * usual))}", rs(b.total))
    return result(rule, "pass", "Amount is within this vendor's usual range.")
