"""FinDoc eval runner: every metric the README publishes, from one command.

    uv run python -m evals.run_evals --smoke                # 40 bills (CI on pull requests)
    uv run python -m evals.run_evals                        # full 300-bill golden set (nightly)
    uv run python -m evals.run_evals --no-ai                # reading + masking only (no API key)
    uv run python -m evals.run_evals --smoke --check-baseline evals/results/baseline-smoke.json

Each bill goes through the app's own steps: read -> mask -> classify -> extract (masked text
only) -> GSTIN repair -> rules engine (in upload order). Bills are fake, so a free-tier
key is allowed. Results: evals/results/<name>.json and .md.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import tempfile
import time
from collections import defaultdict
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from backend.adapters import crypto
from backend.adapters.db.engine import make_engine, make_sessionmaker, run_migrations
from backend.adapters.llm.prompts import load_prompt
from backend.adapters.llm.providers import main_model
from backend.adapters.llm.router import LlmRouter, LlmUnavailable, Request
from backend.adapters.pii.presidio import get_detector
from backend.adapters.rules_files import load_all
from backend.config import Settings
from backend.core.pipeline.classify import classify_rules
from backend.core.pipeline.extract import repair_gstins
from backend.core.pipeline.mask import mask_pages
from backend.core.rules.engine import ListHistory, run_checks
from backend.core.schemas import SCHEMA_VERSION, FoodBill, GstInvoice
from backend.core.schemas.extraction import (
    ClassifyOut,
    FoodOut,
    GstOut,
    to_food_bill,
    to_gst_invoice,
)
from backend.worker.read_task import ReadConfig
from evals.extract_eval import compare
from evals.read_eval import ROOT, SETS, key_values, norm, read_file

RESULTS = ROOT / "evals" / "results"
HEADLINE = [  # (metric path, label) compared against the baseline in CI
    ("classification_accuracy", "Classification"),
    ("extraction.bill_accuracy", "Field accuracy (all bills)"),
    ("checks.recall", "Errors caught (recall)"),
    ("checks.precision", "Alarm precision"),
    ("reading.key_value_recall", "Reading: key values found"),
]


def _squash(s: str) -> str:
    return "".join(s.split()).casefold()


def _get(d: dict[str, Any], path: str) -> Any:
    for part in path.split("."):
        d = d.get(part, {}) if isinstance(d, dict) else {}
    return d if d != {} else None


def _rate(hits: int, total: int) -> float | None:
    return round(hits / total, 3) if total else None


class Paced:
    """Keep under the free tier's requests-per-minute limit."""

    def __init__(self, rpm: float) -> None:
        self.gap = 60 / rpm if rpm > 0 else 0
        self.last = 0.0

    def __call__(self, **kw: Any) -> Any:
        from backend.adapters.llm.router import _default_transport

        wait = self.gap - (time.monotonic() - self.last)
        if wait > 0:
            time.sleep(wait)
        self.last = time.monotonic()
        return _default_transport(**kw)


# ---------------------------------------------------------------- Ask FinDoc reference set

TODAY = date(2026, 11, 15)
ASK_CASES = [
    ("How much did I spend in total?", "SELECT SUM(total_paise) FROM v_bills"),
    ("How much did I spend on food in October 2026?",
     "SELECT SUM(total_paise) FROM v_bills WHERE doc_type = 'food_delivery' AND bill_date BETWEEN '2026-10-01' AND '2026-10-31'"),
    ("How many GST invoices do I have?", "SELECT COUNT(*) FROM v_bills WHERE doc_type = 'gst_invoice'"),
    ("Top 5 vendors by total spend", "SELECT vendor, total_paise FROM v_vendors ORDER BY total_paise DESC LIMIT 5"),
    ("How much GST did I pay on invoices last month?",
     "SELECT SUM(gst_paise) FROM v_tax WHERE doc_type = 'gst_invoice' AND bill_date BETWEEN '2026-10-01' AND '2026-10-31'"),
    ("How many bills have open problems?", "SELECT COUNT(*) FROM v_bills WHERE open_problems > 0"),
    ("Total delivery fees by platform",
     "SELECT platform, SUM(delivery_fee_paise) FROM v_fees GROUP BY platform"),
    ("How much IGST did I pay this financial year?",
     "SELECT SUM(igst_paise) FROM v_tax WHERE bill_date BETWEEN '2026-04-01' AND '2027-03-31'"),
    ("What is my average food order value?",
     "SELECT CAST(ROUND(AVG(total_paise)) AS INTEGER) FROM v_bills WHERE doc_type = 'food_delivery'"),
    ("Which vendor did I spend the most with?", "SELECT vendor FROM v_vendors ORDER BY total_paise DESC LIMIT 1"),
    ("How many duplicate bills were found?",
     "SELECT COUNT(*) FROM v_issues WHERE rule_id = 'duplicate' AND result = 'fail'"),
    ("Total platform fees in September 2026",
     "SELECT SUM(platform_fee_paise) FROM v_fees WHERE bill_date BETWEEN '2026-09-01' AND '2026-09-30'"),
]  # fmt: skip


def _canon(rows: list[tuple[Any, ...]]) -> list[tuple[str, ...]]:
    """Order- and column-name-insensitive form: each row's values sorted, rows sorted."""

    def v(x: Any) -> str:
        return f"{round(x)}" if isinstance(x, float) else str(x)

    return sorted(tuple(sorted(v(x) for x in r)) for r in rows)


def build_confirmed_db(labels: list[dict[str, Any]], path: Path) -> str:
    """A database of the golden bills as if every one had been confirmed (ground truth)."""
    from sqlalchemy.orm import Session

    from backend.adapters.db.models import Bill, BillLine, Check, Document
    from backend.core.bills import summarize

    db = f"sqlite:///{path}"
    run_migrations(db)
    rulesets = load_all(ROOT / "rules")
    history = ListHistory()
    with Session(make_engine(db)) as s:
        for i, lab in enumerate(labels, 1):
            bill: FoodBill | GstInvoice = (
                FoodBill if lab["doc_type"] == "food_delivery" else GstInvoice
            ).model_validate(lab["fields"])
            doc = Document(id=i, sha256=lab["id"], filename=lab["file"], mime="application/pdf", size_bytes=0,
                           is_synthetic=True, status="confirmed", status_reason="", doc_type=lab["doc_type"], source="sample")  # fmt: skip
            s.add(doc)
            s.flush()  # parents before children (no ORM relationships to order them)
            for r in run_checks(bill, rulesets[lab["doc_type"]], history, "29"):
                s.add(Check(document_id=i, rule_id=r.rule_id, rule_version=r.rule_version, rules_file_version="eval",
                            result=r.result, message=r.message, expected=r.expected[:64], actual=r.actual[:64]))  # fmt: skip
            if lab["duplicate_of"] is None:
                history.bills.append(bill)
            sm = summarize(bill)
            row = Bill(id=i, document_id=i, doc_type=sm.doc_type, vendor=sm.vendor, platform=sm.platform,
                       order_id=sm.order_id, gstin=sm.gstin, bill_no=sm.bill_no, bill_date=sm.bill_date,
                       subtotal=sm.subtotal, fees=sm.fees, tax=sm.tax, discount=sm.discount, total=sm.total,
                       fields_json=bill.model_dump_json())  # fmt: skip
            s.add(row)
            s.flush()
            for kind, desc, amount, rate in sm.lines:
                s.add(
                    BillLine(bill_id=i, kind=kind, description=desc, amount=amount, gst_rate=rate)
                )
        s.commit()
    return str(path)


def ask_eval(
    router: LlmRouter, settings: Settings, labels: list[dict[str, Any]], tmp: Path
) -> dict[str, Any]:
    import sqlite3

    from backend.api.ask import SqlOut, run_readonly
    from backend.core.ask.dates import resolve
    from backend.core.ask.sql_guard import SqlRefused, check_sql

    db_path = build_confirmed_db(labels, tmp / "ask.db")
    prompt = load_prompt("ask_sql", settings.prompts_dir)
    correct, failed = 0, []
    for question, reference in ASK_CASES:
        _, ref_rows, _ = run_readonly(db_path, reference)
        resolved = resolve(question, TODAY)
        try:
            out = router.complete(Request(task="ask_sql", prompt=prompt, values={"document": resolved},
                                          is_synthetic=True, tier=2, schema=SqlOut, use_cache=False, escalate=False))  # fmt: skip
            sql = check_sql((out.data or {}).get("sql", "")).sql
            _, rows, _ = run_readonly(db_path, sql)
        except (LlmUnavailable, SqlRefused, sqlite3.Error) as exc:
            failed.append(f"{question} -> {type(exc).__name__}")
            continue
        if _canon(rows) == _canon(ref_rows):
            correct += 1
        else:
            failed.append(f"{question} -> different rows")
    return {
        "questions": len(ASK_CASES),
        "same_rows_as_reference": _rate(correct, len(ASK_CASES)),
        "misses": failed,
    }


# ---------------------------------------------------------------- main run


def run(args: argparse.Namespace) -> dict[str, Any]:
    settings = Settings(
        findoc_mode="demo", **({"llm_main_model": args.model} if args.model else {})
    )  # type: ignore[call-arg]
    model = main_model(settings)
    crypto.configure(b"e" * 32)
    tmp = Path(tempfile.mkdtemp(prefix="findoc-eval-"))
    run_migrations(f"sqlite:///{tmp / 'eval.db'}")
    router = LlmRouter(
        make_sessionmaker(make_engine(f"sqlite:///{tmp / 'eval.db'}")),
        lambda: settings,
        transport=Paced(args.rpm),
    )
    cfg = ReadConfig(
        dpi=200, models_dir=ROOT / "models", hard_scan_confidence=settings.ocr_hard_scan_confidence
    )
    detector = get_detector()
    rulesets = load_all(ROOT / "rules")

    root = SETS[args.set]
    manifest = json.loads((root / "manifest.json").read_text())
    entries = [e for e in manifest["bills"] if not args.smoke or e.get("smoke")]
    if args.limit:
        entries = entries[: args.limit]
    labels = [json.loads((root / e["label"]).read_text()) for e in entries]

    read_hits: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    leaks: dict[str, int] = defaultdict(int)
    leak_details: list[str] = []  # fake values only; never run this on real bills
    pii_total = 0
    classify_ok = 0
    per_field: dict[str, list[bool]] = defaultdict(list)
    per_render: dict[str, list[float]] = defaultdict(list)
    seconds: dict[str, list[float]] = defaultdict(list)
    failures: list[str] = []
    extracted: list[tuple[dict[str, Any], FoodBill | GstInvoice | None]] = []

    for n, lab in enumerate(labels, 1):
        started = time.monotonic()
        pages = read_file(root / lab["file"], cfg)
        text_raw = norm("\n".join(p.text for p in pages))
        for v in key_values(lab).values():
            read_hits[lab["render"]][0] += norm(v) in text_raw
            read_hits[lab["render"]][1] += 1
        masked = mask_pages([p.text for p in pages], detector)
        text = "\n\n".join(masked.pages)
        for kind, value in lab["pii"].items():
            pii_total += 1
            leaked = _squash(value) in _squash(text)
            leaks[kind] += leaked
            if leaked:
                leak_details.append(f"{lab['id']} ({lab['render']}): {kind} {value!r}")
        bill: FoodBill | GstInvoice | None = None
        if not args.no_ai:
            doc_type = classify_rules(text).doc_type
            if doc_type is None:
                try:
                    r = router.complete(Request(task="classify", prompt=load_prompt("classify", settings.prompts_dir),
                                                values={"document": text}, is_synthetic=True, tier=1,
                                                schema=ClassifyOut, escalate=False, use_cache=False))  # fmt: skip
                    doc_type = r.data["doc_type"] if r.data else "unsupported"
                except LlmUnavailable:
                    doc_type = "unsupported"
            classify_ok += doc_type == lab["doc_type"]
            if doc_type in ("food_delivery", "gst_invoice"):
                food = doc_type == "food_delivery"
                try:
                    res = router.complete(Request(
                        task="extract_food" if food else "extract_gst",
                        prompt=load_prompt("extract_food" if food else "extract_gst", settings.prompts_dir),
                        values={"document": text}, is_synthetic=True, tier=2, schema=FoodOut if food else GstOut,
                        schema_version=SCHEMA_VERSION, escalate=True, use_cache=False,
                    ))  # fmt: skip
                    assert res.data is not None
                    out = (FoodOut if food else GstOut).model_validate(res.data)
                    bill = to_food_bill(out) if isinstance(out, FoodOut) else to_gst_invoice(out)
                    repair_gstins(bill)
                except (LlmUnavailable, AssertionError) as exc:
                    failures.append(
                        f"{lab['id']}: {exc.reasons[-1] if isinstance(exc, LlmUnavailable) and exc.reasons else 'no data'}"
                    )
            if bill is not None and bill.doc_type == lab["doc_type"]:
                scores = compare(lab["fields"], json.loads(bill.model_dump_json()))
                for k, ok in scores.items():
                    per_field[k].append(ok)
                per_render[lab["render"]].append(sum(scores.values()) / len(scores))
            else:
                per_render[lab["render"]].append(0.0)
        extracted.append((lab, bill))
        seconds[lab["render"]].append(time.monotonic() - started)
        print(f"[{n}/{len(labels)}] {lab['id']} {lab['render']}", file=sys.stderr, flush=True)

    report: dict[str, Any] = {
        "set": args.set + (" (smoke)" if args.smoke else ""),
        "bills": len(labels),
        "model": None if args.no_ai else model,
        "run_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "prompt_versions": {
            n: load_prompt(n, settings.prompts_dir).id
            for n in ("extract_food", "extract_gst", "ask_sql")
        },
        "rules_versions": {k: v.file_version for k, v in rulesets.items()},
        "reading": {
            "key_value_recall": _rate(
                sum(h for h, _ in read_hits.values()), sum(t for _, t in read_hits.values())
            ),
            "by_render": {k: _rate(h, t) for k, (h, t) in sorted(read_hits.items())},
        },
        "masking": {
            "personal_values": pii_total,
            "leaked": sum(leaks.values()),
            "leaks_by_kind": dict(leaks),
            "leak_details": leak_details,
        },
        "seconds_per_bill_median": {
            k: round(statistics.median(v), 2) for k, v in sorted(seconds.items())
        },
    }
    if args.no_ai:
        return report

    # Checks end to end: the rules engine on what the model extracted, in upload order.
    history = ListHistory()
    caught = injected = false_alarms = alarms = 0
    missed: list[str] = []
    false_alarm_details: list[str] = []
    for lab, bill in extracted:
        expected = lab["expected_checks"]
        got = {}
        if bill is not None and bill.doc_type == lab["doc_type"]:
            got = {
                r.rule_id: r.result
                for r in run_checks(bill, rulesets[lab["doc_type"]], history, "29")
            }
            if lab["duplicate_of"] is None:
                history.bills.append(bill)
        for rule, want in expected.items():
            if want != "pass":
                injected += 1
                caught += got.get(rule) == want
                if got.get(rule) != want:
                    missed.append(
                        f"{lab['id']}: {rule} expected {want}, got {got.get(rule, 'nothing')}"
                    )
            if got.get(rule, "pass") != "pass":
                alarms += 1
                false_alarms += want == "pass"
                if want == "pass":
                    false_alarm_details.append(f"{lab['id']} ({lab['render']}): {rule} {got[rule]}")
    cost = router.month_usage()["cost_paise"]
    report.update({
        "classification_accuracy": _rate(classify_ok, len(labels)),
        "extraction": {
            "bill_accuracy": round(statistics.mean(x for v in per_render.values() for x in v), 3) if per_render else None,
            "by_render": {k: round(statistics.mean(v), 3) for k, v in sorted(per_render.items())},
            "by_field": {k: _rate(sum(v), len(v)) for k, v in sorted(per_field.items())},
            "failures": failures,
        },
        "checks": {
            "flags_expected": injected, "caught": caught, "recall": _rate(caught, injected),
            "flags_raised": alarms, "false_alarms": false_alarms, "precision": _rate(alarms - false_alarms, alarms),
            "missed": missed, "false_alarm_details": false_alarm_details,
        },
        "cost_paise_total": cost,
        "cost_paise_per_bill": round(cost / len(labels), 2) if labels else 0,
    })  # fmt: skip
    if not args.skip_ask:
        report["ask"] = ask_eval(router, settings, labels, tmp)
    return report


def markdown(r: dict[str, Any]) -> str:
    def pct(x: Any) -> str:
        return "—" if x is None else f"{x * 100:.1f}%"

    lines = [
        f"Set: **{r['set']}**, {r['bills']} fake bills · model `{r.get('model') or 'none'}` · {r['run_at'][:10]}",
        "",
    ]
    lines += [
        "| Metric | Text PDF | Scanned PDF | Phone photo | All |",
        "| --- | --- | --- | --- | --- |",
    ]
    rd = r["reading"]["by_render"]
    lines.append(
        f"| Reading: key values found | {pct(rd.get('pdf_text'))} | {pct(rd.get('pdf_image'))} | {pct(rd.get('photo'))} | {pct(r['reading']['key_value_recall'])} |"
    )
    if "extraction" in r:
        ex = r["extraction"]["by_render"]
        lines.append(
            f"| Field accuracy (extraction) | {pct(ex.get('pdf_text'))} | {pct(ex.get('pdf_image'))} | {pct(ex.get('photo'))} | {pct(r['extraction']['bill_accuracy'])} |"
        )
    sec = r["seconds_per_bill_median"]
    lines.append(
        f"| Median seconds per bill | {sec.get('pdf_text', '—')} | {sec.get('pdf_image', '—')} | {sec.get('photo', '—')} | |"
    )
    lines += ["", "| Metric | Result |", "| --- | --- |"]
    m = r["masking"]
    lines.append(f"| Personal details leaked to the AI | {m['leaked']} of {m['personal_values']} |")
    if "checks" in r:
        c = r["checks"]
        lines.append(f"| Classification accuracy | {pct(r['classification_accuracy'])} |")
        lines.append(
            f"| Errors caught (recall) | {pct(c['recall'])} ({c['caught']} of {c['flags_expected']}) |"
        )
        lines.append(
            f"| Alarm precision | {pct(c['precision'])} ({c['false_alarms']} false of {c['flags_raised']}) |"
        )
        lines.append(f"| Cost per bill | ₹{r['cost_paise_per_bill'] / 100:.2f} (free tier) |")
    if "ask" in r:
        lines.append(
            f"| Ask FinDoc: same rows as reference SQL | {pct(r['ask']['same_rows_as_reference'])} of {r['ask']['questions']} questions |"
        )
    if "extraction" in r:
        weakest = sorted((v, k) for k, v in r["extraction"]["by_field"].items() if v is not None)[
            :4
        ]
        lines += ["", "Weakest fields: " + ", ".join(f"{k} {pct(v)}" for v, k in weakest)]
    return "\n".join(lines) + "\n"


def check_baseline(report: dict[str, Any], baseline_path: Path, tolerance: float) -> list[str]:
    baseline = json.loads(baseline_path.read_text())
    drops = []
    for path, label in HEADLINE:
        old, new = _get(baseline, path), _get(report, path)
        if old is not None and new is not None and new < old - tolerance:
            drops.append(f"{label}: {old * 100:.1f}% -> {new * 100:.1f}%")
    return drops


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--set", default="golden", choices=sorted(SETS))
    parser.add_argument("--smoke", action="store_true")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--model", default="")
    parser.add_argument("--rpm", type=float, default=12)
    parser.add_argument("--no-ai", action="store_true")
    parser.add_argument("--skip-ask", action="store_true")
    parser.add_argument("--name", default="")
    parser.add_argument("--check-baseline", type=Path)
    parser.add_argument(
        "--tolerance", type=float, default=0.02, help="allowed drop (0.02 = 2 points)"
    )
    args = parser.parse_args()

    report = run(args)
    name = args.name or ("latest-smoke" if args.smoke else "latest")
    RESULTS.mkdir(parents=True, exist_ok=True)
    (RESULTS / f"{name}.json").write_text(json.dumps(report, indent=2) + "\n")
    (RESULTS / f"{name}.md").write_text(markdown(report))
    print(markdown(report))
    if args.check_baseline:
        drops = check_baseline(report, args.check_baseline, args.tolerance)
        if drops:
            print("Accuracy dropped more than allowed:\n  " + "\n  ".join(drops), file=sys.stderr)
            sys.exit(1)
        print("No metric dropped more than the allowed tolerance.")


if __name__ == "__main__":
    main()
