"""Route a question: about the user's bill data, about using FinDoc, or out of scope.
Rules first; unclear questions are treated as data questions (the SQL guard and the
"couldn't answer reliably" fallback keep that safe)."""

from __future__ import annotations

import re
from typing import Literal

Route = Literal["data", "help", "out_of_scope"]

DATA = re.compile(
    r"\b(spen[dt]|spending|paid|pay|cost|total|sum|how much|how many|average|avg|most|least|"
    r"top|highest|lowest|biggest|gst|cgst|sgst|igst|tax|fee|fees|charge|bill|bills|invoice|"
    r"invoices|order|orders|vendor|vendors|seller|restaurant|platform|discount|coupon|"
    r"overcharge|problem|error|duplicate|month|week|year|fy|quarter|delivery|packaging)\b",
    re.I,
)
HELP = re.compile(
    r"\b(how (do|can) i|how to|what is findoc|what does findoc|upload|install|setting|settings|"
    r"privacy|private|delete|mode|api key|export|backup|pin)\b",
    re.I,
)
OUT = re.compile(
    r"\b(weather|news|joke|poem|recipe|stock price|cricket|movie|write (me )?(a|an)|translate|"
    r"who is|capital of|tax advice|should i (file|claim))\b",
    re.I,
)

HELP_ANSWERS = [
    (
        r"upload",
        "Go to Upload bills and drop PDFs, photos or screenshots (up to 50 at once). In Demo mode, try the sample bills instead.",
    ),
    (
        r"delete",
        "Open a bill and choose Delete bill, or select several in Bills & review. Settings has Delete everything.",
    ),
    (r"export|excel|pdf|ca pack", "Open Reports and use Export Excel, PDF summary or CA pack."),
    (
        r"privacy|private|mode|api key",
        "FinDoc runs on your computer. Personal details are masked before any AI reads a bill, and real bills never go to a free AI service. Change the mode in Settings.",
    ),
]
DEFAULT_HELP = "FinDoc reads your bills, checks every amount, GST rate and fee, and lets you confirm them. Ask me about your confirmed bills, like 'How much GST did I pay last month?'"


def route(question: str) -> Route:
    q = question.strip()
    if not q or OUT.search(q):
        return "out_of_scope"
    if HELP.search(q) and not re.search(r"\bhow (much|many)\b", q, re.I):
        return "help"
    if DATA.search(q):
        return "data"
    return "out_of_scope"


def help_answer(question: str) -> str:
    for pattern, text in HELP_ANSWERS:
        if re.search(pattern, question, re.I):
            return text
    return DEFAULT_HELP
