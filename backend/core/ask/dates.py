"""Turn relative dates in a question into exact ones, using today's date.

"last month" -> "last month (2026-10-01 to 2026-10-31)". Done before the question
reaches a model and before the cache key is built, so "this month" asked in a new month
never reuses an old query.
"""

from __future__ import annotations

import calendar
import re
from datetime import date, timedelta

MONTHS = {m.lower(): i for i, m in enumerate(calendar.month_name) if m}
MONTHS |= {m.lower(): i for i, m in enumerate(calendar.month_abbr) if m}


def _month_range(year: int, month: int) -> tuple[date, date]:
    return date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1])


def _shift_month(d: date, months: int) -> tuple[int, int]:
    total = d.year * 12 + (d.month - 1) + months
    return total // 12, total % 12 + 1


def _quarter(year: int, first_month: int) -> tuple[date, date]:
    return date(year, first_month, 1), _month_range(year, first_month + 2)[1]


def _fy_start(d: date) -> int:
    """Indian financial year starts on 1 April."""
    return d.year if d.month >= 4 else d.year - 1


def _fmt(a: date, b: date) -> str:
    return f"{a.isoformat()} to {b.isoformat()}"


def resolve(question: str, today: date) -> str:
    """Append the exact date range after each relative date phrase."""
    q = question

    def add(pattern: str, rng: tuple[date, date]) -> None:
        nonlocal q
        q = re.sub(pattern, lambda m: f"{m.group(0)} ({_fmt(*rng)})", q, count=1, flags=re.I)

    add(r"\bthis month\b", _month_range(today.year, today.month))
    add(r"\blast month\b|\bprevious month\b", _month_range(*_shift_month(today, -1)))
    add(r"\bthis year\b", (date(today.year, 1, 1), date(today.year, 12, 31)))
    add(r"\blast year\b", (date(today.year - 1, 1, 1), date(today.year - 1, 12, 31)))
    fy = _fy_start(today)
    add(
        r"\bthis (?:financial year|fy)\b|\bcurrent (?:financial year|fy)\b",
        (date(fy, 4, 1), date(fy + 1, 3, 31)),
    )
    add(
        r"\blast (?:financial year|fy)\b|\bprevious (?:financial year|fy)\b",
        (date(fy - 1, 4, 1), date(fy, 3, 31)),
    )
    add(r"\btoday\b", (today, today))
    add(r"\byesterday\b", (today - timedelta(days=1), today - timedelta(days=1)))
    week_start = today - timedelta(days=today.weekday())
    add(r"\bthis week\b", (week_start, today))
    add(r"\blast week\b", (week_start - timedelta(days=7), week_start - timedelta(days=1)))
    # Quarters: Jan-Mar, Apr-Jun, Jul-Sep, Oct-Dec (the same blocks as financial-year
    # quarters, so "Q3 of the FY" and "this quarter" in October agree).
    qy, qm = today.year, (today.month - 1) // 3 * 3 + 1
    add(r"\b(?:this|current) quarter\b", _quarter(qy, qm))
    py, pm = _shift_month(date(qy, qm, 1), -3)
    add(r"\b(?:last|previous) quarter\b", _quarter(py, pm))
    m = re.search(r"\b(?:last|past) (\d{1,3}) days\b", q, re.I)
    if m:
        add(re.escape(m.group(0)), (today - timedelta(days=int(m.group(1)) - 1), today))

    # "in October" / "October 2026" / "Oct 2025": a named month (this year unless given,
    # or last year if that month hasn't happened yet this year).
    def named(match: re.Match[str]) -> str:
        month = MONTHS[match.group("m").lower()]
        year = int(match.group("y")) if match.group("y") else today.year
        if not match.group("y") and month > today.month:
            year -= 1
        return f"{match.group(0)} ({_fmt(*_month_range(year, month))})"

    # "May" is also an everyday word ("May I know..."): only as a month after
    # in/of/for/during, or with a year.
    names = "|".join(sorted((m for m in MONTHS if m != "may"), key=len, reverse=True))
    q = re.sub(rf"\b(?P<m>{names})\b(?:\s+(?P<y>20\d\d))?(?!\s*\()", named, q, flags=re.I)
    q = re.sub(
        r"(?:(?<=\bin )|(?<=\bof )|(?<=\bfor )|(?<=during ))(?P<m>may)\b(?:\s+(?P<y>20\d\d))?(?!\s*\()",
        named,
        q,
        flags=re.I,
    )
    q = re.sub(r"\b(?P<m>may)\s+(?P<y>20\d\d)\b(?!\s*\()", named, q, flags=re.I)
    return q
