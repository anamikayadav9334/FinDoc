"""Check model-written SQL before it runs (sqlglot).

Allowed: exactly one SELECT (CTEs and sub-selects included) that reads only the approved
views, calls only plain aggregate/date/text functions, and has no comments. A LIMIT of
at most MAX_ROWS is enforced. Anything else is refused with a reason.
"""

from __future__ import annotations

from dataclasses import dataclass

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError

ALLOWED_VIEWS = frozenset({"v_bills", "v_fees", "v_tax", "v_vendors", "v_issues"})
MAX_ROWS = 500

# Functions sqlglot models are standard SQL (aggregates, dates, text) and safe here.
# SQLite's dangerous ones (load_extension, readfile, writefile, fts3_tokenizer, ...)
# are not modelled and arrive as Anonymous, so only these Anonymous names are allowed.
_ALLOWED_ANON = {
    "strftime", "date", "julianday", "ifnull", "total", "printf", "instr", "replace",
    "substr", "lower", "upper", "length", "round", "abs", "coalesce", "nullif", "iif",
}  # fmt: skip
_FORBIDDEN = (
    exp.Insert, exp.Update, exp.Delete, exp.Drop, exp.Create, exp.Alter, exp.Command,
    exp.Pragma, exp.Attach, exp.Detach, exp.Transaction, exp.Commit, exp.Rollback, exp.Set,
    exp.Merge, exp.Into,
)  # fmt: skip


class SqlRefused(ValueError):
    """The query is not allowed. The message says why (shown to the model on retry)."""


@dataclass(frozen=True)
class CheckedSql:
    sql: str
    tables: frozenset[str]


def check_sql(sql: str, max_rows: int = MAX_ROWS) -> CheckedSql:
    text = sql.strip().rstrip(";").strip()
    if not text:
        raise SqlRefused("empty query")
    if "--" in text or "/*" in text or "*/" in text:
        raise SqlRefused("comments are not allowed")
    if ";" in text:
        raise SqlRefused("only one statement is allowed")
    try:
        statements = sqlglot.parse(text, read="sqlite")
    except ParseError as exc:
        raise SqlRefused(f"not valid SQL: {str(exc).splitlines()[0][:120]}") from exc
    if len(statements) != 1 or statements[0] is None:
        raise SqlRefused("only one statement is allowed")
    tree = statements[0]
    if not isinstance(tree, exp.Select | exp.Union | exp.Intersect | exp.Except):
        raise SqlRefused("only SELECT queries are allowed")

    for node in tree.walk():
        if isinstance(node, _FORBIDDEN):
            raise SqlRefused(f"{type(node).__name__.upper()} is not allowed")
        if isinstance(node, exp.Anonymous) and str(node.name).lower() not in _ALLOWED_ANON:
            raise SqlRefused(f"function {node.name} is not allowed")

    cte_names = {c.alias_or_name.lower() for c in tree.find_all(exp.CTE)}
    tables = set()
    for t in tree.find_all(exp.Table):
        name = t.name.lower()
        if t.args.get("db") or t.args.get("catalog"):
            raise SqlRefused("schema-qualified tables are not allowed")
        if name in cte_names:
            continue
        if name not in ALLOWED_VIEWS:
            raise SqlRefused(
                f"table {t.name} is not allowed; use {', '.join(sorted(ALLOWED_VIEWS))}"
            )
        tables.add(name)
    if not tables:
        raise SqlRefused("the query must read from one of the views")

    limit = tree.args.get("limit")
    current = None
    if limit is not None:
        try:
            current = int(limit.expression.this)
        except (AttributeError, TypeError, ValueError):
            current = None
    if current is None or current > max_rows:
        tree = tree.limit(max_rows, copy=False)
    return CheckedSql(sql=tree.sql(dialect="sqlite"), tables=frozenset(tables))
