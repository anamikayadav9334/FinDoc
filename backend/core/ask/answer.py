"""Write the answer from the result rows. Every number shown comes from the rows; the
model only wrote the query."""

from __future__ import annotations

from typing import Any

from backend.core.money import format_inr


def is_money(column: str) -> bool:
    return column.lower().endswith("_paise") or column.lower() in {"paise"}


def label(column: str) -> str:
    name = column[:-6] if column.lower().endswith("_paise") else column
    return name.replace("_", " ").strip().capitalize() or column


def cell(column: str, value: Any) -> str:
    if value is None:
        return "—"
    if is_money(column) and isinstance(value, int | float):
        return format_inr(round(value), "₹")
    if isinstance(value, float):
        return f"{value:,.2f}"
    return str(value)


def write_answer(
    columns: list[str], rows: list[tuple[Any, ...]], truncated: bool
) -> dict[str, Any]:
    """{headline, columns (labels), rows (formatted strings)}."""
    table = [[cell(c, v) for c, v in zip(columns, r, strict=True)] for r in rows]
    if not rows:
        headline = "No confirmed bills match that."
    elif len(rows) == 1 and len(columns) == 1:
        headline = f"**{table[0][0]}**"
    elif len(rows) == 1:
        parts = [f"{label(c)}: **{v}**" for c, v in zip(columns, table[0], strict=True)]
        headline = " · ".join(parts)
    else:
        headline = f"{len(rows)} results" + (" (first 500 shown)" if truncated else "") + "."
    return {"headline": headline, "columns": [label(c) for c in columns], "rows": table}
