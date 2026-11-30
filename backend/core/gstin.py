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
