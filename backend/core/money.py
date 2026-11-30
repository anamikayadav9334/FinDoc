"""Money helpers. All amounts are integer paise; percentages are Decimals."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

Paise = int

HUNDRED = Decimal(100)


def round_paise(value: Decimal) -> Paise:
    """Round a Decimal amount of paise to the nearest paisa, halves away from zero."""
    return int(value.quantize(Decimal(1), rounding=ROUND_HALF_UP))


def percent_of(amount: Paise, rate_percent: Decimal) -> Paise:
    """`rate_percent`% of `amount`, rounded to the paisa (e.g. 5% of 10000 = 500)."""
    return round_paise(Decimal(amount) * rate_percent / HUNDRED)


def tax_inside_inclusive(amount: Paise, rate_percent: Decimal) -> Paise:
    """GST contained in a GST-inclusive amount: amount * r / (100 + r)."""
    return round_paise(Decimal(amount) * rate_percent / (HUNDRED + rate_percent))


def rupees_to_paise(rupees: Decimal | str | int) -> Paise:
    return round_paise(Decimal(rupees) * HUNDRED)


def format_inr(amount: Paise, symbol: str = "") -> str:
    """Indian digit grouping with two decimals: 12345678 -> '1,23,456.78'."""
    sign = "-" if amount < 0 else ""
    rupees, paise = divmod(abs(amount), 100)
    digits = str(rupees)
    if len(digits) > 3:
        head, tail = digits[:-3], digits[-3:]
        groups: list[str] = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        digits = ",".join([*groups, tail])
    return f"{sign}{symbol}{digits}.{paise:02d}"
