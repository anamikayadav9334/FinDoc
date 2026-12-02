"""Rules engine: dated rule definitions + plain-Python checks.

The model only reads fields; every money check runs here. A bill is checked against the
rule versions in force on its bill date, never today's.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Literal, Protocol

from backend.core.schemas.bills import FoodBill, GstInvoice

Result = Literal["pass", "warn", "fail"]
Bill = FoodBill | GstInvoice


@dataclass(frozen=True)
class RuleDef:
    id: str
    version: int
    effective_from: date
    effective_to: date | None = None
    params: dict[str, Any] = field(default_factory=dict)
    description: str = ""
    source: str = ""

    def in_force(self, on: date) -> bool:
        return self.effective_from <= on and (self.effective_to is None or on <= self.effective_to)


@dataclass(frozen=True)
class RuleSet:
    doc_type: str
    file_version: str
    rules: tuple[RuleDef, ...]
    defaults: dict[str, Any] = field(default_factory=dict)

    def for_date(self, on: date) -> dict[str, RuleDef]:
        """The version of each rule in force on `on`."""
        chosen: dict[str, RuleDef] = {}
        for r in self.rules:
            if r.in_force(on) and (
                r.id not in chosen or r.effective_from > chosen[r.id].effective_from
            ):
                chosen[r.id] = r
        return chosen


@dataclass(frozen=True)
class CheckResult:
    rule_id: str
    rule_version: int
    result: Result
    message: str
    expected: str = ""
    actual: str = ""


class RulesError(ValueError):
    pass


def _as_date(value: Any) -> date:
    return value if isinstance(value, date) else date.fromisoformat(str(value))


def parse_ruleset(data: dict[str, Any]) -> RuleSet:
    """Validate a ruleset loaded from YAML (file reading happens in the caller)."""
    try:
        rules = []
        for raw in data["rules"]:
            to = raw.get("effective_to")
            rules.append(
                RuleDef(
                    id=str(raw["id"]),
                    version=int(raw["version"]),
                    effective_from=_as_date(raw["effective_from"]),
                    effective_to=None if to is None else _as_date(to),
                    params=dict(raw.get("params") or {}),
                    description=str(raw.get("description", "")),
                    source=str(raw.get("source", "")),
                )
            )
        ruleset = RuleSet(
            doc_type=str(data["ruleset"]),
            file_version=str(data["file_version"]),
            rules=tuple(rules),
            defaults=dict(data.get("defaults") or {}),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise RulesError(f"invalid rules file: {exc}") from exc
    _check_no_overlaps(ruleset)
    return ruleset


def _check_no_overlaps(rs: RuleSet) -> None:
    by_id: dict[str, list[RuleDef]] = {}
    for r in rs.rules:
        by_id.setdefault(r.id, []).append(r)
    for rule_id, versions in by_id.items():
        versions.sort(key=lambda r: r.effective_from)
        for a, b in zip(versions, versions[1:], strict=False):
            if a.effective_to is None or a.effective_to >= b.effective_from:
                raise RulesError(f"{rule_id}: versions {a.version} and {b.version} overlap")


class History(Protocol):
    """Earlier bills (in upload order) that this bill is compared with."""

    def food_orders(self) -> Iterable[tuple[str, str]]: ...
    def invoices(self, seller_gstin: str | None, seller_name: str) -> Sequence[GstInvoice]: ...


@dataclass
class ListHistory:
    """In-memory history (tests, evals, and the app's history adapter)."""

    bills: list[Bill] = field(default_factory=list)

    def food_orders(self) -> Iterable[tuple[str, str]]:
        return [(b.platform.casefold(), b.order_id) for b in self.bills if isinstance(b, FoodBill)]

    def invoices(self, seller_gstin: str | None, seller_name: str) -> Sequence[GstInvoice]:
        out = []
        for b in self.bills:
            if not isinstance(b, GstInvoice):
                continue
            same_gstin = bool(seller_gstin) and b.seller_gstin == seller_gstin
            if same_gstin or b.seller_name.casefold() == seller_name.casefold():
                out.append(b)
        return out


@dataclass(frozen=True)
class Context:
    history: History
    home_state: str
    tolerance: int = 100
    in_force: dict[str, RuleDef] = field(default_factory=dict)  # all rules on the bill date


CheckFn = Callable[[Any, RuleDef, Context], CheckResult]
_REGISTRY: dict[tuple[str, str], CheckFn] = {}


def check(doc_type: str, rule_id: str) -> Callable[[CheckFn], CheckFn]:
    def register(fn: CheckFn) -> CheckFn:
        _REGISTRY[(doc_type, rule_id)] = fn
        return fn

    return register


def run_checks(
    bill: Bill, ruleset: RuleSet, history: History, home_state: str
) -> list[CheckResult]:
    from backend.core.rules import food, gst  # noqa: F401  (registers the checks)

    on = bill.bill_date if isinstance(bill, FoodBill) else bill.invoice_date
    tolerance = int(ruleset.defaults.get("tolerance_paise", 100))
    in_force = ruleset.for_date(on)
    ctx = Context(history=history, home_state=home_state, tolerance=tolerance, in_force=in_force)
    results = []
    for rule_id, rule in in_force.items():
        fn = _REGISTRY.get((ruleset.doc_type, rule_id))
        if fn is None:
            raise RulesError(f"no check implemented for {ruleset.doc_type}.{rule_id}")
        results.append(fn(bill, rule, ctx))
    return results


def result(
    rule: RuleDef, outcome: Result, message: str, expected: str = "", actual: str = ""
) -> CheckResult:
    return CheckResult(rule.id, rule.version, outcome, message, expected, actual)
