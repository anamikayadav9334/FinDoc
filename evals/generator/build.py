"""Build synthetic bills (ground truth + injected errors + expected check results).

Each document carries:
  - `bill`: the fields as PRINTED (a FoodBill or GstInvoice), i.e. extraction ground truth
  - `errors`: injected errors (at most one per bill)
  - `expected_checks`: rule_id -> pass | warn | fail, for every rule of that bill type
  - `pii`: the personal values printed on it (masking must remove all of them)
"""

from __future__ import annotations

import copy
import random
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, Literal

from backend.core.gstin import CHARSET
from backend.core.money import percent_of, rupees_to_paise, tax_inside_inclusive
from backend.core.schemas import ExtraCharge, FoodBill, GstInvoice, LineItem
from evals.generator import fake

DocType = Literal["food_delivery", "gst_invoice"]
Render = Literal["pdf_text", "pdf_image", "photo"]

DELIVERY_GST_FROM = date(2025, 9, 22)
FOOD_GST_RATE = Decimal(5)
FEE_GST_RATE = Decimal(18)
HOME_STATE = "29"  # Settings home state assumed by labels when buyer GSTIN is missing

FOOD_RULES = [
    "food_gst", "delivery_fee_gst", "platform_fee_gst", "total_math",
    "discount_applied", "extra_charges", "gstin_format", "duplicate",
]  # fmt: skip
GST_RULES = [
    "gstin_format", "tax_split", "line_math", "tax_math",
    "rate_history", "required_fields", "duplicate", "outlier",
]  # fmt: skip

# error -> [(rule_id, result)]
ERROR_EFFECTS: dict[str, list[tuple[str, str]]] = {
    "food:wrong_gst_rate": [("food_gst", "fail")],
    "food:gst_twice": [("platform_fee_gst", "fail")],
    "food:bad_total": [("total_math", "fail")],
    "food:missing_discount": [("discount_applied", "fail"), ("total_math", "fail")],
    "food:invalid_gstin": [("gstin_format", "fail")],
    "food:delivery_gst_early": [("delivery_fee_gst", "fail")],
    "food:duplicate": [("duplicate", "fail")],
    "gst:wrong_gst_rate": [("tax_math", "fail")],
    "gst:bad_total": [("tax_math", "fail")],
    "gst:invalid_gstin": [("gstin_format", "fail")],
    "gst:tax_split": [("tax_split", "fail")],
    "gst:line_math": [("line_math", "fail")],
    "gst:missing_field": [("required_fields", "fail")],
    "gst:duplicate": [("duplicate", "fail")],
    "gst:near_duplicate": [("duplicate", "warn")],
    "gst:outlier": [("outlier", "warn")],
    "gst:rate_history": [("rate_history", "warn")],
}

HISTORY_ERRORS = {"outlier", "rate_history"}


@dataclass
class Doc:
    doc_type: DocType
    bill: FoodBill | GstInvoice
    ctx: dict[str, Any]
    pii: dict[str, str]
    layout: str
    errors: list[str] = field(default_factory=list)
    duplicate_of: Doc | None = None
    render: Render = "pdf_text"
    render_params: dict[str, Any] = field(default_factory=dict)
    id: str = ""
    seq: int = 0
    smoke: bool = False

    @property
    def bill_date(self) -> date:
        b = self.bill
        return b.bill_date if isinstance(b, FoodBill) else b.invoice_date

    def expected_checks(self) -> dict[str, str]:
        prefix = "food" if self.doc_type == "food_delivery" else "gst"
        rules = FOOD_RULES if prefix == "food" else GST_RULES
        out = dict.fromkeys(rules, "pass")
        if isinstance(self.bill, FoodBill) and self.bill.extra_charges:
            out["extra_charges"] = "warn"
        for err in self.errors:
            for rule, result in ERROR_EFFECTS[f"{prefix}:{err}"]:
                if out[rule] != "fail":
                    out[rule] = result
        return out


@dataclass(frozen=True)
class Plan:
    food: dict[str, int]
    gst: dict[str, int]
    start: date
    end: date
    render_weights: dict[Render, float]


GOLDEN_PLAN = Plan(
    food={
        "clean": 80, "wrong_gst_rate": 12, "gst_twice": 12, "bad_total": 12,
        "missing_discount": 10, "invalid_gstin": 8, "delivery_gst_early": 8, "duplicate": 8,
    },
    gst={
        "clean": 82, "wrong_gst_rate": 8, "bad_total": 8, "invalid_gstin": 8, "tax_split": 8,
        "line_math": 8, "missing_field": 6, "outlier": 5, "rate_history": 5,
        "duplicate": 6, "near_duplicate": 6,
    },
    start=date(2025, 6, 1),
    end=date(2026, 11, 15),
    render_weights={"pdf_text": 0.4, "pdf_image": 0.25, "photo": 0.35},
)  # fmt: skip

SAMPLES_PLAN = Plan(
    food={"clean": 5, "wrong_gst_rate": 1, "gst_twice": 1, "bad_total": 1, "missing_discount": 1, "duplicate": 1},
    gst={"clean": 6, "tax_split": 1, "invalid_gstin": 1, "line_math": 1, "near_duplicate": 1},
    start=date(2026, 8, 1),
    end=date(2026, 11, 15),
    render_weights={"pdf_text": 0.7, "pdf_image": 0.1, "photo": 0.2},
)  # fmt: skip


# --------------------------------------------------------------------------- helpers


def _price(rng: random.Random, lo: int, hi: int) -> int:
    """A menu-style price in paise (whole rupees, often ending in 9 or 0)."""
    rupees = rng.randint(lo, hi)
    rupees = rupees - rupees % 10 + rng.choice([0, 9, 5])
    return rupees_to_paise(max(rupees, 1))


def _corrupt_gstin(rng: random.Random, gstin: str) -> str:
    choice = rng.random()
    if choice < 0.7:  # wrong check character
        wrong = rng.choice([c for c in CHARSET if c != gstin[14]])
        return gstin[:14] + wrong
    if choice < 0.85:  # dropped a character
        i = rng.randint(2, 13)
        return gstin[:i] + gstin[i + 1 :]
    return "99" + gstin[2:]  # invalid state code


def _food_total(b: FoodBill) -> int:
    return (
        b.item_total + b.packaging_fee + b.delivery_fee + b.delivery_fee_gst
        + b.platform_fee + b.platform_fee_gst + sum(c.amount for c in b.extra_charges)
        + b.food_gst - b.discount
    )  # fmt: skip


def _food_gst(base: int, rate: Decimal) -> int:
    half = percent_of(base, rate / 2)  # printed as CGST + SGST, each half the rate
    return 2 * half


# --------------------------------------------------------------------------- food bills

PLATFORMS = {"quickbite": ("QuickBite", "QB"), "tastygo": ("TastyGo", "TG")}


def make_food(rng: random.Random, d: date, customers: list[fake.Person]) -> Doc:
    layout = rng.choice(sorted(PLATFORMS))
    platform, prefix = PLATFORMS[layout]
    customer = rng.choice(customers)
    rest = fake.restaurant(rng, customer.state_code)

    items = []
    for dish, lo, hi in rng.sample(fake.DISHES, rng.randint(1, 4)):
        qty = rng.choice([1, 1, 1, 2, 2, 3])
        unit = _price(rng, lo, hi)
        items.append(
            LineItem(description=dish, quantity=Decimal(qty), unit_price=unit, amount=unit * qty)
        )
    item_total = sum(i.amount for i in items)

    packaging = rupees_to_paise(rng.randint(10, 40)) if rng.random() < 0.7 else 0
    delivery = 0 if rng.random() < 0.2 else rupees_to_paise(rng.randint(15, 60))
    delivery_gst = percent_of(delivery, FEE_GST_RATE) if d >= DELIVERY_GST_FROM else 0

    inclusive = rng.random() < 0.5
    if inclusive:
        platform_fee, platform_gst = rupees_to_paise(rng.choice([5, 6, 8, 10, 12, 15])), 0
    else:
        platform_fee = rng.randint(400, 1300)
        platform_gst = percent_of(platform_fee, FEE_GST_RATE)

    extras = []
    if rng.random() < 0.2:
        kind, label = rng.choice(
            [("surge", "Surge fee"), ("rain", "Rain fee"), ("small_order", "Small order fee"),
             ("late_night", "Late night fee")]
        )  # fmt: skip
        extras.append(
            ExtraCharge(kind=kind, label=label, amount=rupees_to_paise(rng.randint(10, 30)))
        )  # type: ignore[arg-type]

    discount, coupon = 0, None
    if rng.random() < 0.4:
        coupon = rng.choice(fake.COUPONS)
        discount = min(rupees_to_paise(rng.choice([40, 50, 60, 75, 100])), item_total // 2)

    bill = FoodBill(
        platform=platform,
        restaurant_name=rest.name,
        restaurant_gstin=rest.gstin,
        order_id=fake.order_id(rng, prefix),
        bill_date=d,
        items=items,
        item_total=item_total,
        packaging_fee=packaging,
        delivery_fee=delivery,
        delivery_fee_gst=delivery_gst,
        platform_fee=platform_fee,
        platform_fee_gst=platform_gst,
        platform_fee_inclusive=inclusive,
        extra_charges=extras,
        food_gst=_food_gst(item_total + packaging, FOOD_GST_RATE),
        food_gst_rate=FOOD_GST_RATE,
        discount=discount,
        coupon_code=coupon,
        total=0,
    )
    bill.total = _food_total(bill)
    ctx = {
        "customer": customer.__dict__,
        "restaurant_address": rest.address,
        "order_time": f"{rng.randint(11, 23):02d}:{rng.randint(0, 59):02d}",
        "payment": rng.choice(["UPI", "UPI", "Card", "Cash on delivery"]),
    }
    pii = {"name": customer.name, "phone": customer.phone, "address": customer.address}
    if ctx["payment"] == "UPI":
        pii["upi"] = customer.upi
    if layout == "tastygo":
        pii["email"] = customer.email
    return Doc("food_delivery", bill, ctx, pii, layout)


def apply_food_error(rng: random.Random, doc: Doc, err: str) -> None:
    b = doc.bill
    assert isinstance(b, FoodBill)
    if err == "wrong_gst_rate":
        b.food_gst = _food_gst(b.item_total + b.packaging_fee, Decimal(rng.choice([12, 18])))
    elif err == "gst_twice":
        b.platform_fee_inclusive = True
        b.platform_fee = rupees_to_paise(rng.choice([6, 8, 10, 12]))
        b.platform_fee_gst = tax_inside_inclusive(b.platform_fee, FEE_GST_RATE)
    elif err == "missing_discount":
        if not b.discount:
            b.coupon_code = rng.choice(fake.COUPONS)
            b.discount = min(rupees_to_paise(rng.choice([50, 60, 75])), b.item_total // 2)
    elif err == "invalid_gstin":
        assert b.restaurant_gstin
        b.restaurant_gstin = _corrupt_gstin(rng, b.restaurant_gstin)
    elif err == "delivery_gst_early":
        assert b.bill_date < DELIVERY_GST_FROM
        if not b.delivery_fee:
            b.delivery_fee = rupees_to_paise(rng.randint(20, 50))
        b.delivery_fee_gst = percent_of(b.delivery_fee, FEE_GST_RATE)
    elif err != "bad_total":
        raise ValueError(err)

    b.total = _food_total(b)
    if err == "bad_total":
        b.total += rng.choice([-1, 1]) * rng.randint(500, 5000)
    elif err == "missing_discount":
        b.total += b.discount
    doc.errors.append(err)


# --------------------------------------------------------------------------- GST invoices


@dataclass
class VendorProfile:
    biz: fake.Business
    basket: list[tuple[fake.CatalogueItem, int, Decimal]]  # item, unit price paise, base qty
    code: str
    counter: int = 0


def make_vendor(rng: random.Random) -> VendorProfile:
    biz = fake.vendor(rng)
    items = rng.sample(
        fake.CATALOGUE[biz.category], rng.randint(2, min(4, len(fake.CATALOGUE[biz.category])))
    )
    basket = []
    for it in items:
        unit = rupees_to_paise(rng.randint(it.min_rupees, it.max_rupees))
        base_qty = Decimal(rng.randint(5, 40)) if it.fractional_qty else Decimal(rng.randint(1, 12))
        basket.append((it, unit, base_qty))
    code = "".join(w[0] for w in biz.name.split()[:3]).upper()
    return VendorProfile(biz, basket, code, counter=rng.randint(10, 400))


def _fy(d: date) -> str:
    start = d.year if d.month >= 4 else d.year - 1
    return f"{start % 100:02d}-{(start + 1) % 100:02d}"


def _gst_taxes(
    inv: GstInvoice, intra: bool, rate_override: dict[Decimal, Decimal] | None = None
) -> list[dict[str, Any]]:
    """Recompute taxes and total from the printed lines; return per-rate groups to print."""
    groups: dict[Decimal, int] = {}
    printed: list[dict[str, Any]] = []
    for line in inv.lines:
        assert line.gst_rate is not None
        groups[line.gst_rate] = groups.get(line.gst_rate, 0) + line.amount
    inv.taxable_value = sum(groups.values())
    inv.cgst = inv.sgst = inv.igst = 0
    for rate, taxable in groups.items():
        applied = (rate_override or {}).get(rate, rate)
        if intra:
            half = percent_of(taxable, applied / 2)
            inv.cgst += half
            inv.sgst += half
            printed.append(
                {"rate": rate, "taxable": taxable, "cgst": half, "sgst": half, "igst": 0}
            )
        else:
            igst = percent_of(taxable, applied)
            inv.igst += igst
            printed.append({"rate": rate, "taxable": taxable, "cgst": 0, "sgst": 0, "igst": igst})
    inv.total = inv.taxable_value + inv.cgst + inv.sgst + inv.igst
    return printed


def make_gst(
    rng: random.Random, d: date, vendor: VendorProfile, buyer: fake.Business, contact: fake.Person
) -> Doc:
    lines = []
    for item, unit, base_qty in vendor.basket:
        factor = Decimal(rng.randint(75, 130)) / 100
        if item.fractional_qty:
            qty = (base_qty * factor).quantize(Decimal("0.1"))
        else:
            qty = Decimal(max(1, round(base_qty * factor)))
        amount = int((qty * unit).to_integral_value())
        lines.append(
            LineItem(description=item.description, quantity=qty, unit_price=unit, amount=amount,
                     hsn=item.hsn, gst_rate=item.gst_rate)
        )  # fmt: skip
    vendor.counter += rng.randint(1, 30)
    buyer_has_gstin = rng.random() < 0.85
    inv = GstInvoice(
        seller_name=vendor.biz.name,
        seller_gstin=vendor.biz.gstin,
        buyer_name=buyer.name,
        buyer_gstin=buyer.gstin if buyer_has_gstin else None,
        invoice_no=f"{vendor.code}/{_fy(d)}/{vendor.counter:04d}",
        invoice_date=d,
        lines=lines,
        taxable_value=0,
        total=0,
    )
    intra = vendor.biz.state_code == buyer.state_code
    groups = _gst_taxes(inv, intra)
    ctx = {
        "tax_groups": groups,
        "seller_address": vendor.biz.address,
        "buyer_address": buyer.address,
        "contact": contact.__dict__,
        "intra": intra,
        "vendor_code": vendor.code,
        "units": {it.description: it.unit for it, _, _ in vendor.basket},
    }
    pii = {
        "name": contact.name,
        "phone": contact.phone,
        "email": contact.email,
        "address": buyer.address,
    }
    return Doc("gst_invoice", inv, ctx, pii, rng.choice(["classic", "compact", "letterhead"]))


def apply_gst_error(rng: random.Random, doc: Doc, err: str) -> None:
    inv = doc.bill
    assert isinstance(inv, GstInvoice)
    intra: bool = doc.ctx["intra"]
    if err == "wrong_gst_rate":
        rate = rng.choice([line.gst_rate for line in inv.lines])
        assert rate is not None
        wrong = Decimal(12) if rate != 12 else Decimal(18)
        doc.ctx["tax_groups"] = _gst_taxes(inv, intra, {rate: wrong})
    elif err == "bad_total":
        inv.total += rng.choice([-1, 1]) * rng.randint(1000, 50000)
    elif err == "invalid_gstin":
        assert inv.seller_gstin
        inv.seller_gstin = _corrupt_gstin(rng, inv.seller_gstin)
    elif err == "tax_split":
        doc.ctx["intra"] = not intra  # print the wrong kind of tax
        doc.ctx["tax_groups"] = _gst_taxes(inv, not intra)
    elif err == "line_math":
        line = rng.choice(inv.lines)
        line.amount += rupees_to_paise(rng.randint(50, 500))
        doc.ctx["tax_groups"] = _gst_taxes(inv, intra)
    elif err == "missing_field":
        inv.invoice_no = None
    elif err == "outlier":
        for line in inv.lines:
            line.quantity = line.quantity * 8
            line.amount = int((line.quantity * (line.unit_price or 0)).to_integral_value())
        doc.ctx["tax_groups"] = _gst_taxes(inv, intra)
    elif err == "rate_history":
        line = rng.choice(inv.lines)
        line.gst_rate = Decimal(5) if line.gst_rate == 18 else Decimal(18)
        doc.ctx["tax_groups"] = _gst_taxes(inv, intra)
    else:
        raise ValueError(err)
    doc.errors.append(err)


# --------------------------------------------------------------------------- dataset


def _dates(rng: random.Random, n: int, start: date, end: date) -> list[date]:
    span = (end - start).days
    return sorted(start + timedelta(days=rng.randint(0, span)) for _ in range(n))


def _assign(
    rng: random.Random,
    docs: list[Doc],
    counts: dict[str, int],
    eligible: dict[str, Any],
    apply: Any,
) -> None:
    free = [d for d in docs if not d.errors]
    # Most constrained errors first so they find eligible bills.
    for err in sorted((e for e in counts if e not in {"clean", "duplicate", "near_duplicate"}),
                      key=lambda e: e not in eligible):  # fmt: skip
        pool = [d for d in free if eligible.get(err, lambda _d: True)(d)]
        if len(pool) < counts[err]:
            raise RuntimeError(f"not enough eligible bills for {err}")
        for d in rng.sample(pool, counts[err]):
            apply(rng, d, err)
            free.remove(d)


def _copy_doc(rng: random.Random, original: Doc, err: str) -> Doc:
    dup = copy.deepcopy(original)
    dup.errors = [err]
    dup.duplicate_of = original
    if err == "near_duplicate":
        assert isinstance(dup.bill, GstInvoice)
        dup.bill.invoice_date = original.bill_date + timedelta(days=rng.randint(1, 6))
        code = original.ctx["vendor_code"]
        dup.bill.invoice_no = f"{code}/{_fy(dup.bill.invoice_date)}/{rng.randint(5000, 9999):04d}"
    dup.layout = original.layout
    return dup


def build_dataset(plan: Plan, seed: int) -> list[Doc]:
    rng = random.Random(seed)

    # ---- food
    customers = [fake.person(rng) for _ in range(3)]
    n_food = sum(v for k, v in plan.food.items() if k != "duplicate")
    food_dates = _dates(rng, n_food, plan.start, plan.end)
    if plan.start < DELIVERY_GST_FROM and n_food >= 2:  # boundary bills for the dated rule
        food_dates[0], food_dates[1] = DELIVERY_GST_FROM - timedelta(days=1), DELIVERY_GST_FROM
        food_dates.sort()
    food = [make_food(rng, d, customers) for d in food_dates]
    _assign(rng, food, plan.food, {"delivery_gst_early": lambda d: d.bill_date < DELIVERY_GST_FROM},
            apply_food_error)  # fmt: skip

    # ---- GST invoices
    owner = fake.person(rng)
    buyer_city = next(c for c in fake.CITIES if c[1] == HOME_STATE)
    buyer = fake.Business(
        rng.choice(fake.BUYER_BUSINESSES),
        fake.build_gstin(HOME_STATE, fake.pan(rng, "P", owner.name), "1"),
        fake.address(rng, buyer_city), buyer_city[0], HOME_STATE,
    )  # fmt: skip
    n_gst = sum(v for k, v in plan.gst.items() if k not in {"duplicate", "near_duplicate"})
    vendors = [make_vendor(rng) for _ in range(max(3, n_gst // 10))]
    # Guarantee both intra- and inter-state vendors.
    vendors[0].biz = fake.Business(vendors[0].biz.name, fake.build_gstin(HOME_STATE, vendors[0].biz.gstin[2:12]),
                                   vendors[0].biz.address, buyer_city[0], HOME_STATE, vendors[0].biz.category)  # fmt: skip
    gst_docs = []
    for d in _dates(rng, n_gst, plan.start, plan.end):
        v = rng.choice(vendors)
        doc = make_gst(rng, d, v, buyer, owner)
        doc.ctx["vendor_index"] = vendors.index(v)
        # Clean bills must not look like "possible duplicates" (same seller + total within
        # 7 days); fixed-price items can collide, so nudge the price like a real price change.
        inv = doc.bill
        assert isinstance(inv, GstInvoice)
        while any(o.bill.seller_gstin == inv.seller_gstin and o.bill.total == inv.total
                  and (inv.invoice_date - o.bill_date).days <= 7 for o in gst_docs):  # fmt: skip
            line = inv.lines[0]
            line.unit_price = (line.unit_price or 0) + 100
            line.amount = int((line.quantity * line.unit_price).to_integral_value())
            doc.ctx["tax_groups"] = _gst_taxes(inv, doc.ctx["intra"])
        gst_docs.append(doc)

    def history(doc: Doc) -> int:
        return sum(1 for o in gst_docs if o.ctx["vendor_index"] == doc.ctx["vendor_index"]
                   and o.bill_date < doc.bill_date and not o.errors)  # fmt: skip

    _assign(rng, gst_docs, plan.gst,
            {"outlier": lambda d: history(d) >= 3, "rate_history": lambda d: history(d) >= 1},
            apply_gst_error)  # fmt: skip

    # ---- duplicates (copies of clean bills, rendered differently)
    extra: list[Doc] = []
    for docs, counts in ((food, plan.food), (gst_docs, plan.gst)):
        clean = [d for d in docs if not d.errors]
        for err in ("duplicate", "near_duplicate"):
            for original in rng.sample(clean, counts.get(err, 0)):
                clean.remove(original)
                extra.append(_copy_doc(rng, original, err))

    every = food + gst_docs
    for i, d in enumerate(every):
        d.seq = i
    for i, d in enumerate(extra, start=len(every)):
        d.seq = i
    every += extra

    # Upload order: by bill date; a copy comes after its original.
    every.sort(key=lambda d: (d.bill_date, d.duplicate_of is not None, d.seq))
    counters = {"food_delivery": 0, "gst_invoice": 0}
    for d in every:
        counters[d.doc_type] += 1
        d.id = f"{'food' if d.doc_type == 'food_delivery' else 'gst'}-{counters[d.doc_type]:03d}"

    weights = plan.render_weights
    for d in every:
        d.render = rng.choices(list(weights), weights=list(weights.values()))[0]
        if d.duplicate_of is not None and d.render == d.duplicate_of.render:
            d.render = "photo" if d.render != "photo" else "pdf_text"
    return every


def pick_smoke(docs: list[Doc], seed: int, size: int = 40) -> None:
    """Mark a balanced subset for the CI smoke eval: every error type, every render,
    both doc types, plus the originals any chosen duplicate needs."""
    rng = random.Random(seed)
    chosen: list[Doc] = []
    seen: set[str] = set()
    for d in docs:
        key = f"{d.doc_type}:{d.errors[0] if d.errors else 'clean'}"
        if key not in seen and not (set(d.errors) & HISTORY_ERRORS):
            seen.add(key)
            chosen.append(d)
    for d in list(chosen):
        if d.duplicate_of is not None and d.duplicate_of not in chosen:
            chosen.append(d.duplicate_of)
    pool = [d for d in docs if d not in chosen and not d.errors]
    rng.shuffle(pool)
    for d in pool:
        if len(chosen) >= size:
            break
        if d.render not in {c.render for c in chosen} or len(chosen) < size:
            chosen.append(d)
    for d in chosen:
        d.smoke = True
