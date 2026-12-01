"""Money helpers. All amounts are integer paise; percentages are Decimals."""

from __future__ import annotations

import re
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


# Amounts as real bills print them: "₹1,234.50", "Rs. 99/-", "1,23,456", "INR 45.5",
# "(50.00)" or "-50" for a discount, "1.234,56" (European grouping), "8.125" (3 decimals).
_CURRENCY = re.compile(r"(?i)(?:₹|\brs\.?|\binr\b|/-)")
_EURO_GROUPED = re.compile(r"^\d{1,3}(?:\.\d{3})+(?:,\d{1,2})?$")
_GROUPED = re.compile(r"^\d{1,3}(?:,\d{2,3})*(?:\.\d+)?$")
_PLAIN = re.compile(r"^\d+(?:\.\d+)?$")


def parse_amount(text: str) -> Paise | None:
    """A printed amount as integer paise, or None if it isn't clearly one amount.

    Any number of decimals is accepted: 0 or 1 are padded ("45.5" -> 4550), more than 2
    are rounded half-up to the paisa ("8.125" -> 813). No floats are used anywhere.
    """
    s = text.strip().replace("−", "-").replace("–", "-")
    negative = False
    if s.startswith("(") and s.endswith(")"):
        negative, s = True, s[1:-1].strip()
    s = _CURRENCY.sub("", s).strip()
    if s.startswith("-"):
        negative, s = True, s[1:].strip()
    elif s.endswith("-") and not s.endswith("/-"):
        negative, s = True, s[:-1].strip()
    s = _CURRENCY.sub("", s).replace(" ", "")
    if _EURO_GROUPED.match(s) and ("," in s or s.count(".") > 1):
        s = s.replace(".", "").replace(",", ".")
    elif _GROUPED.match(s):
        s = s.replace(",", "")
    if not _PLAIN.match(s):
        return None
    value = round_paise(Decimal(s) * HUNDRED)
    return -value if negative else value
