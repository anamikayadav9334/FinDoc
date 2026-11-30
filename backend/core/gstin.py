"""GSTIN structure and checksum (pure logic, shared by the generator and the rules engine).

Format (15 chars): 2-digit state code + 10-char PAN + entity number + 'Z' (default)
+ checksum character.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

CHARSET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"

STATE_CODES: dict[str, str] = {
    "01": "Jammu and Kashmir",
    "02": "Himachal Pradesh",
    "03": "Punjab",
    "04": "Chandigarh",
    "05": "Uttarakhand",
    "06": "Haryana",
    "07": "Delhi",
    "08": "Rajasthan",
    "09": "Uttar Pradesh",
    "10": "Bihar",
    "11": "Sikkim",
    "12": "Arunachal Pradesh",
    "13": "Nagaland",
    "14": "Manipur",
    "15": "Mizoram",
    "16": "Tripura",
    "17": "Meghalaya",
    "18": "Assam",
    "19": "West Bengal",
    "20": "Jharkhand",
    "21": "Odisha",
    "22": "Chhattisgarh",
    "23": "Madhya Pradesh",
    "24": "Gujarat",
    "26": "Dadra and Nagar Haveli and Daman and Diu",
    "27": "Maharashtra",
    "29": "Karnataka",
    "30": "Goa",
    "31": "Lakshadweep",
    "32": "Kerala",
    "33": "Tamil Nadu",
    "34": "Puducherry",
    "35": "Andaman and Nicobar Islands",
    "36": "Telangana",
    "37": "Andhra Pradesh",
    "38": "Ladakh",
    "97": "Other Territory",
}

_PATTERN = re.compile(r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")


def checksum_char(first14: str) -> str:
    """Checksum character for the first 14 characters of a GSTIN."""
    if len(first14) != 14:
        raise ValueError("need exactly 14 characters")
    total = 0
    for i, ch in enumerate(first14.upper()):
        product = CHARSET.index(ch) * (1 if i % 2 == 0 else 2)
        total += product // 36 + product % 36
    return CHARSET[(36 - total % 36) % 36]


def build_gstin(state_code: str, pan: str, entity: str = "1") -> str:
    body = f"{state_code}{pan}{entity}Z"
    return body + checksum_char(body)


@dataclass(frozen=True)
class GstinCheck:
    valid: bool
    reason: str


def validate_gstin(value: str) -> GstinCheck:
    gstin = value.strip().upper()
    if len(gstin) != 15:
        return GstinCheck(False, f"GSTIN should be 15 characters, found {len(gstin)}.")
    if not _PATTERN.match(gstin):
        return GstinCheck(False, "GSTIN does not follow the standard pattern.")
    if gstin[:2] not in STATE_CODES:
        return GstinCheck(False, f"State code {gstin[:2]} is not a valid GST state code.")
    if checksum_char(gstin[:14]) != gstin[14]:
        return GstinCheck(False, "GSTIN check digit does not match; it may be mistyped.")
    return GstinCheck(True, "GSTIN is valid.")


def state_code_of(gstin: str | None) -> str | None:
    if gstin and len(gstin) >= 2 and gstin[:2] in STATE_CODES:
        return gstin[:2]
    return None


# Characters OCR commonly confuses, by what the position must be.
_TO_DIGIT = {
    "O": "0",
    "D": "0",
    "Q": "0",
    "I": "1",
    "L": "1",
    "Z": "2",
    "S": "5",
    "B": "8",
    "G": "6",
    "T": "7",
}
_TO_LETTER = {"0": "O", "1": "I", "2": "Z", "5": "S", "8": "B", "6": "G", "7": "T"}
_DIGIT_POS = {0, 1, 7, 8, 9, 10}
_LETTER_POS = {2, 3, 4, 5, 6, 11}


def repair_gstin(value: str) -> str | None:
    """Fix OCR look-alikes (1/I/l, 0/O, 5/S ...) using each position's type, then confirm
    with the check digit. Returns the repaired GSTIN, or None if it can't be made valid.
    Only unambiguous fixes are accepted: exactly one candidate must pass the checksum."""
    raw = "".join(value.split()).upper()
    if len(raw) != 15:
        return None
    chars = list(raw)
    for i in _DIGIT_POS:
        chars[i] = _TO_DIGIT.get(chars[i], chars[i])
    for i in _LETTER_POS:
        chars[i] = _TO_LETTER.get(chars[i], chars[i])
    if chars[13] in {"2", "S"}:  # position 14 is the letter Z by default
        chars[13] = "Z"
    base = "".join(chars)
    if validate_gstin(base).valid:
        return base
    # Position 12 (entity number) and 15 (check) may be digit or letter: try look-alikes.
    candidates = set()
    swaps = {**_TO_DIGIT, **_TO_LETTER}
    for i in (12, 14):
        alt = swaps.get(base[i])
        if alt:
            candidate = base[:i] + alt + base[i + 1 :]
            if validate_gstin(candidate).valid:
                candidates.add(candidate)
    return candidates.pop() if len(candidates) == 1 else None
