"""Patterns for personal data in Indian bills, shared by masking and log redaction.

Every pattern refuses to match inside a longer run of letters/digits, so GSTINs,
order IDs and invoice numbers are never cut into.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_B = r"(?<![A-Za-z0-9])"  # not preceded by a letter/digit
_E = r"(?![A-Za-z0-9])"  # not followed by one
_NUM_END = r"(?!\d|[.,]\d)"  # number ends here (a comma or full stop may follow, not decimals)

EMAIL = re.compile(
    _B + r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}" + _E
)
# UPI handle: name@bank with no dot-TLD (emails are matched first).
UPI = re.compile(_B + r"[A-Za-z0-9.\-_]{2,}@[A-Za-z]{2,}" + r"(?![A-Za-z0-9.])")
# OCR often glues a label to the number ("Phone+91..." / "Mobile9876..."): a leading "+"
# or a phone label is a safe boundary even right after a letter.
_PHONE_LABEL = r"(?:(?<=[Pp]hone)|(?<=PHONE)|(?<=[Mm]obile)|(?<=[Mm]ob)|(?<=[Tt]el)|(?<=[Pp]h))"
PHONE = re.compile(
    r"(?:\+\s?91[\s\-]?|(?:"
    + _B
    + "|"
    + _PHONE_LABEL
    + r")(?:00\s?91[\s\-]?|0)?)"
    + r"(?:[6-9]\d{4}[\s\-]?\d{5}|[6-9]\d{2}[\s\-]?\d{3}[\s\-]?\d{4})"
    + _NUM_END
)
# Landline with STD code ("0522-2345678", "011 23456789"). The separator is required and
# a hyphen/slash/letter before the 0 is refused, so "INV-0012-345678" never matches.
LANDLINE = re.compile(
    r"(?:\+\s?91[\s\-]?\(?|(?<![A-Za-z0-9\-/])\(?0)[1-9]\d{1,3}\)?[\s\-]\d{6,8}" + _NUM_END
)
PAN = re.compile(_B + r"[A-Z]{3}[ABCFGHJLPT][A-Z]\d{4}[A-Z]" + _E)
AADHAAR = re.compile(_B + r"[2-9]\d{3}[\s\-]?\d{4}[\s\-]?\d{4}" + _NUM_END)
CARD = re.compile(_B + r"(?:\d[\s\-]?){12,18}\d" + _NUM_END)
PIN_CODE = re.compile(r"(?<![\d,.])[1-9]\d{2}\s?\d{3}(?![\d]|\.\d)")

_VERHOEFF_D = [
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 9], [1, 2, 3, 4, 0, 6, 7, 8, 9, 5],
    [2, 3, 4, 0, 1, 7, 8, 9, 5, 6], [3, 4, 0, 1, 2, 8, 9, 5, 6, 7],
    [4, 0, 1, 2, 3, 9, 5, 6, 7, 8], [5, 9, 8, 7, 6, 0, 4, 3, 2, 1],
    [6, 5, 9, 8, 7, 1, 0, 4, 3, 2], [7, 6, 5, 9, 8, 2, 1, 0, 4, 3],
    [8, 7, 6, 5, 9, 3, 2, 1, 0, 4], [9, 8, 7, 6, 5, 4, 3, 2, 1, 0],
]  # fmt: skip
_VERHOEFF_P = [
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 9], [1, 5, 7, 6, 2, 8, 3, 0, 9, 4],
    [5, 8, 0, 3, 7, 9, 6, 1, 4, 2], [8, 9, 1, 6, 0, 4, 3, 5, 2, 7],
    [9, 4, 5, 3, 1, 2, 6, 8, 7, 0], [4, 2, 8, 6, 5, 7, 3, 9, 0, 1],
    [2, 7, 9, 3, 8, 0, 6, 4, 1, 5], [7, 0, 4, 6, 9, 1, 3, 2, 5, 8],
]  # fmt: skip


def digits(s: str) -> str:
    return "".join(ch for ch in s if ch.isdigit())


def verhoeff_ok(number: str) -> bool:
    c = 0
    for i, ch in enumerate(reversed(digits(number))):
        c = _VERHOEFF_D[c][_VERHOEFF_P[i % 8][int(ch)]]
    return c == 0


def luhn_ok(number: str) -> bool:
    ds = [int(d) for d in digits(number)]
    if not 13 <= len(ds) <= 19:
        return False
    total = 0
    for i, d in enumerate(reversed(ds)):
        if i % 2:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


@dataclass(frozen=True)
class Rule:
    kind: str
    pattern: re.Pattern[str]
    check: object = None  # optional validator(str) -> bool


# Order matters for log redaction: emails before UPI handles, cards before phones.
# A long number right after an order/bill/invoice label, a barcode label, or a platform
# name ("Zomato[7012345678]") is an order reference, not a phone number, even when it
# has a phone number's shape. Masking and the final leak check both use this.
# The platform name only counts in its bracket form: "Swiggy: 9876543210" is a phone.
ORDER_REF = re.compile(
    r"(?i)(?:(?:order\s*(?:id|no\.?|number|#)|bill\s*(?:no\.?|number)|invoice\s*(?:no\.?|number|#)"
    r"|barcode|txn\s*id|transaction\s*id|ref(?:erence)?\s*(?:no\.?|id))\s*[:#\-\[(]*"
    r"|(?:zomato|swiggy|blinkit|zepto)\s*[\[(])"
    r"\s*(?P<num>\d[\d ]{6,22}\d)"
)


def order_refs(text: str) -> set[str]:
    """Digits of every order-reference number in the text."""
    return {digits(m.group("num")) for m in ORDER_REF.finditer(text)}


LOG_RULES = [
    Rule("EMAIL", EMAIL),
    Rule("UPI", UPI),
    Rule("CARD", CARD, luhn_ok),
    Rule("AADHAAR", AADHAAR, verhoeff_ok),
    Rule("PHONE", PHONE),
    Rule("PHONE", LANDLINE),
    Rule("PAN", PAN),
]


def redact(text: str) -> str:
    """Scrub contact and ID numbers from free text (used for logs)."""
    for rule in LOG_RULES:

        def sub(m: re.Match[str], rule: Rule = rule) -> str:
            if callable(rule.check) and not rule.check(m.group(0)):
                return m.group(0)
            return f"[{rule.kind}]"

        text = rule.pattern.sub(sub, text)
    return text
