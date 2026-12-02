"""Food-delivery bill checks. Wording says "possible error, please check", never "fraud"."""

from __future__ import annotations

from decimal import Decimal

from backend.core.gstin import validate_gstin
from backend.core.money import format_inr, percent_of
from backend.core.rules.engine import CheckResult, Context, RuleDef, check, result
from backend.core.schemas.bills import FoodBill

DT = "food_delivery"
PLEASE_CHECK = "Possible error, please check."


def rs(paise: int) -> str:
    return format_inr(paise, "₹")


def pct(rate: Decimal) -> str:
    return f"{rate.normalize():f}%"


def _before_discount(b: FoodBill) -> int:
    return (
        b.item_total + b.packaging_fee + b.delivery_fee + b.delivery_fee_gst + b.platform_fee
        + b.platform_fee_gst + sum(c.amount for c in b.extra_charges) + b.food_gst
    )  # fmt: skip


def _fee_rate(ctx: Context, rule_id: str) -> Decimal:
    r = ctx.in_force.get(rule_id)
    return Decimal(str(r.params.get("rate", 0))) if r else Decimal(0)


def _net_delivery(b: FoodBill) -> int:
    return max(0, b.delivery_fee - b.delivery_discount)


@check(DT, "food_gst")
def food_gst(b: FoodBill, rule: RuleDef, ctx: Context) -> CheckResult:
    rate = Decimal(str(rule.params["rate"]))
    base = b.item_total + b.packaging_fee
    expected = 2 * percent_of(base, rate / 2)  # printed as CGST + SGST halves

    if b.gst_by_operator and b.food_gst == 0:
        msg = (
            "No GST on this bill: it says the platform pays the GST on food under section 9(5). "
            "That GST appears on the platform's own invoice, not here."
        )
        return result(rule, "pass", msg, rs(0), rs(0))

    if b.taxes_combined:
        # One "Taxes" line: food GST plus GST on whichever fees are taxed on this bill.
        platform = (
            0
            if b.platform_fee_inclusive
            else percent_of(b.platform_fee, _fee_rate(ctx, "platform_fee_gst"))
        )
        delivery = percent_of(_net_delivery(b), _fee_rate(ctx, "delivery_fee_gst"))
        food = f"{pct(rate)} on food ({rs(expected)})"
        options = [
            (expected, f"{pct(rate)} GST on food ({rs(expected)})"),
            (expected + platform, f"{food} + GST on the platform fee ({rs(platform)})"),
            (expected + delivery, f"{food} + GST on delivery ({rs(delivery)})"),
            (
                expected + platform + delivery,
                f"{food} + GST on platform fee ({rs(platform)}) and delivery ({rs(delivery)})",
            ),
        ]
        for amount, explain in options:
            if abs(b.food_gst - amount) <= ctx.tolerance:
                msg = f"Taxes of {rs(b.food_gst)} match {explain}."
                return result(rule, "pass", msg, rs(amount), rs(b.food_gst))
        full = options[-1][0]
        more = "more" if b.food_gst > full else "less"
        msg = (
            f"Taxes of {rs(b.food_gst)} don't match {pct(rate)} GST on food plus GST on the fees "
            f"(up to {rs(full)}): {rs(abs(b.food_gst - full))} {more}. {PLEASE_CHECK}"
        )
        return result(rule, "fail", msg, rs(full), rs(b.food_gst))

    if abs(b.food_gst - expected) <= ctx.tolerance:
        return result(
            rule, "pass", f"GST on food is {pct(rate)} as expected.", rs(expected), rs(b.food_gst)
        )
    implied = (Decimal(b.food_gst) * 100 / base).quantize(Decimal("0.1")) if base else Decimal(0)
    more = "more" if b.food_gst > expected else "less"
    msg = (
        f"GST on food looks like {pct(implied)} instead of {pct(rate)}: "
        f"{rs(abs(b.food_gst - expected))} {more} than expected. {PLEASE_CHECK}"
    )
    return result(rule, "fail", msg, rs(expected), rs(b.food_gst))


@check(DT, "delivery_fee_gst")
def delivery_fee_gst(b: FoodBill, rule: RuleDef, ctx: Context) -> CheckResult:
    if b.taxes_combined and b.delivery_fee_gst == 0:
        return result(rule, "pass", "Included in the single Taxes line (checked with GST on food).")
    rate = Decimal(str(rule.params["rate"]))
    net = _net_delivery(b)
    expected = percent_of(net, rate)
    waived = f" The delivery fee of {rs(b.delivery_fee)} was waived." if b.delivery_discount else ""
    if abs(b.delivery_fee_gst - expected) <= ctx.tolerance:
        msg = "GST on the delivery fee is as expected for this date." + waived
        return result(rule, "pass", msg, rs(expected), rs(b.delivery_fee_gst))
    if rate == 0:
        msg = (
            f"GST of {rs(b.delivery_fee_gst)} was charged on the delivery fee, but no GST applied "
            f"to delivery fees on {b.bill_date:%d %b %Y}. {PLEASE_CHECK}"
        )
    else:
        msg = (
            f"GST on the delivery fee should be {rs(expected)} ({pct(rate)}), but the bill shows "
            f"{rs(b.delivery_fee_gst)}.{waived} {PLEASE_CHECK}"
        )
    return result(rule, "fail", msg, rs(expected), rs(b.delivery_fee_gst))


@check(DT, "platform_fee_gst")
def platform_fee_gst(b: FoodBill, rule: RuleDef, ctx: Context) -> CheckResult:
    rate = Decimal(str(rule.params["rate"]))
    if b.platform_fee_inclusive:
        if b.platform_fee_gst > 0:
            msg = (
                f"GST on platform fee appears twice: {rs(b.platform_fee_gst)} extra. The fee "
                f"already includes GST. {PLEASE_CHECK}"
            )
            return result(rule, "fail", msg, rs(0), rs(b.platform_fee_gst))
        return result(rule, "pass", "Platform fee includes GST; no extra GST added.", rs(0), rs(0))
    if b.taxes_combined and b.platform_fee_gst == 0:
        return result(rule, "pass", "Included in the single Taxes line (checked with GST on food).")
    expected = percent_of(b.platform_fee, rate)
    if abs(b.platform_fee_gst - expected) <= ctx.tolerance:
        msg = "GST on the platform fee is as expected."
        return result(rule, "pass", msg, rs(expected), rs(b.platform_fee_gst))
    msg = (
        f"GST on the platform fee should be {rs(expected)} ({pct(rate)}), but the bill shows "
        f"{rs(b.platform_fee_gst)}. {PLEASE_CHECK}"
    )
    return result(rule, "fail", msg, rs(expected), rs(b.platform_fee_gst))


@check(DT, "total_math")
def total_math(b: FoodBill, rule: RuleDef, ctx: Context) -> CheckResult:
    expected = _before_discount(b) - b.discount - b.delivery_discount
    diff = b.total - expected
    if abs(diff) <= ctx.tolerance:
        return result(rule, "pass", "The total adds up.", rs(expected), rs(b.total))
    more = "more" if diff > 0 else "less"
    msg = (
        f"The amount paid is {rs(abs(diff))} {more} than the items, fees and taxes add up to. "
        f"{PLEASE_CHECK}"
    )
    return result(rule, "fail", msg, rs(expected), rs(b.total))


@check(DT, "discount_applied")
def discount_applied(b: FoodBill, rule: RuleDef, ctx: Context) -> CheckResult:
    if b.discount <= 0:
        return result(rule, "pass", "No discount on this bill.")
    before = _before_discount(b) - b.delivery_discount
    if abs(b.total - before) <= ctx.tolerance:
        coupon = f" ({b.coupon_code})" if b.coupon_code else ""
        msg = (
            f"The discount of {rs(b.discount)}{coupon} is shown but was not taken off the total. "
            f"{PLEASE_CHECK}"
        )
        return result(rule, "fail", msg, rs(before - b.discount), rs(b.total))
    return result(rule, "pass", f"The discount of {rs(b.discount)} was applied.")


@check(DT, "extra_charges")
def extra_charges(b: FoodBill, rule: RuleDef, ctx: Context) -> CheckResult:
    charges = [c for c in b.extra_charges if c.kind != "donation"]
    if not charges:
        donated = [c for c in b.extra_charges if c.kind == "donation"]
        note = f" Donation of {rs(sum(c.amount for c in donated))} included." if donated else ""
        return result(rule, "pass", "No extra charges." + note)
    listed = ", ".join(f"{c.label} {rs(c.amount)}" for c in charges)
    total = sum(c.amount for c in charges)
    return result(rule, "warn", f"Extra charges on this order: {listed}.", "", rs(total))


@check(DT, "gstin_format")
def gstin_format(b: FoodBill, rule: RuleDef, ctx: Context) -> CheckResult:
    if not b.restaurant_gstin:
        return result(rule, "warn", "No restaurant GSTIN on this bill.")
    v = validate_gstin(b.restaurant_gstin)
    if v.valid:
        return result(rule, "pass", "Restaurant GSTIN is valid.", "", b.restaurant_gstin)
    msg = f"Restaurant GSTIN {b.restaurant_gstin}: {v.reason} {PLEASE_CHECK}"
    return result(rule, "fail", msg, "", b.restaurant_gstin)


@check(DT, "duplicate")
def duplicate(b: FoodBill, rule: RuleDef, ctx: Context) -> CheckResult:
    if (b.platform.casefold(), b.order_id) in set(ctx.history.food_orders()):
        msg = f"Order {b.order_id} on {b.platform} was already added. It is counted once."
        return result(rule, "fail", msg, "", b.order_id)
    return result(rule, "pass", "Not a duplicate.")
