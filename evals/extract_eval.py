"""Extraction eval (M6): field accuracy on the golden set with a real model.

    uv run python -m evals.extract_eval --smoke            # 40 bills (default model from .env)
    uv run python -m evals.extract_eval --limit 100 --rpm 12
    uv run python -m evals.extract_eval --model gemini/gemini-2.0-flash

Bills are fake, so a free-tier key is allowed. Each bill goes through the same steps as
the app: read -> mask -> classify -> extract (masked text only) -> GSTIN repair.
"""

from __future__ import annotations

import argparse
import json
import statistics
import tempfile
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

from backend.adapters import crypto
from backend.adapters.db.engine import make_engine, make_sessionmaker, run_migrations
from backend.adapters.llm.prompts import load_prompt
from backend.adapters.llm.router import LlmRouter, LlmUnavailable, Request
from backend.adapters.pii.presidio import get_detector
from backend.config import Settings
from backend.core.pipeline.classify import classify_rules
from backend.core.pipeline.extract import repair_gstins
from backend.core.pipeline.mask import mask_pages
from backend.core.schemas import SCHEMA_VERSION
from backend.core.schemas.extraction import (
    ClassifyOut,
    FoodOut,
    GstOut,
    to_food_bill,
    to_gst_invoice,
)
from backend.worker.read_task import ReadConfig
from evals.read_eval import ROOT, SETS, read_file

MONEY = {
    "item_total", "packaging_fee", "delivery_fee", "delivery_fee_gst", "platform_fee",
    "platform_fee_gst", "food_gst", "discount", "total", "taxable_value", "cgst", "sgst", "igst",
}  # fmt: skip
EXACT = {"order_id", "invoice_no", "restaurant_gstin", "seller_gstin", "buyer_gstin", "bill_date",
         "invoice_date", "platform_fee_inclusive", "coupon_code", "food_gst_rate"}  # fmt: skip
NAMES = {"platform", "restaurant_name", "seller_name", "buyer_name"}


def _norm(v: Any) -> Any:
    return " ".join(str(v).split()).casefold() if isinstance(v, str) else v


def compare(truth: dict[str, Any], got: dict[str, Any]) -> dict[str, bool]:
    out: dict[str, bool] = {}
    for k in MONEY | EXACT | NAMES:
        if k in truth:
            t, g = truth[k], got.get(k)
            if k == "food_gst_rate":
                out[k] = g is not None and float(g) == float(t)
            else:
                out[k] = _norm(t) == _norm(g)
    lines_key = "items" if "items" in truth else "lines"
    t_lines, g_lines = truth[lines_key], got.get(lines_key, [])
    out["line_count"] = len(t_lines) == len(g_lines)
    out["line_amounts"] = sorted(x["amount"] for x in t_lines) == sorted(
        x["amount"] for x in g_lines
    )
    return out


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--set", default="golden", choices=sorted(SETS))
    parser.add_argument("--smoke", action="store_true", help="the 40-bill smoke subset")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--render", choices=["pdf_text", "pdf_image", "photo"])
    parser.add_argument("--model", default="", help="override the main model")
    parser.add_argument("--rpm", type=float, default=12, help="max model calls per minute")
    parser.add_argument(
        "--out", type=Path, default=ROOT / "evals" / "results" / "extract_latest.json"
    )
    args = parser.parse_args()

    settings = Settings(
        findoc_mode="demo", **({"llm_main_model": args.model} if args.model else {})
    )  # type: ignore[call-arg]
    crypto.configure(b"e" * 32)
    tmp = Path(tempfile.mkdtemp(prefix="findoc-eval-"))
    db = f"sqlite:///{tmp / 'eval.db'}"
    run_migrations(db)
    sessions = make_sessionmaker(make_engine(db))
    last_call = [0.0]

    def paced(**kw: Any) -> Any:
        from backend.adapters.llm.router import _default_transport

        wait = 60 / args.rpm - (time.monotonic() - last_call[0])
        if wait > 0:
            time.sleep(wait)
        last_call[0] = time.monotonic()
        return _default_transport(**kw)

    router = LlmRouter(sessions, lambda: settings, transport=paced)
    cfg = ReadConfig(dpi=200, models_dir=ROOT / "models", hard_scan_confidence=0.8)
    detector = get_detector()
    root = SETS[args.set]
    manifest = json.loads((root / "manifest.json").read_text())
    entries = [e for e in manifest["bills"] if (not args.smoke or e.get("smoke"))
               and (not args.render or e["render"] == args.render)]  # fmt: skip
    if args.limit:
        entries = entries[: args.limit]

    per_field: dict[str, list[bool]] = defaultdict(list)
    per_render: dict[str, list[float]] = defaultdict(list)
    classify_ok, failures, secs, models_used = 0, [], [], defaultdict(int)
    for n, entry in enumerate(entries, 1):
        label = json.loads((root / entry["label"]).read_text())
        started = time.monotonic()
        pages = read_file(root / label["file"], cfg)
        masked = mask_pages([p.text for p in pages], detector)
        text = "\n\n".join(masked.pages)
        doc_type = classify_rules(text).doc_type
        if doc_type is None:
            try:
                r = router.complete(Request(task="classify", prompt=load_prompt("classify", settings.prompts_dir),
                                            values={"document": text}, is_synthetic=True, tier=1,
                                            schema=ClassifyOut, escalate=False))  # fmt: skip
                doc_type = r.data["doc_type"] if r.data else "unsupported"
            except LlmUnavailable:
                doc_type = "unsupported"
        classify_ok += doc_type == label["doc_type"]
        if doc_type not in ("food_delivery", "gst_invoice"):
            failures.append(f"{label['id']}: classified as {doc_type}")
            continue
        food = doc_type == "food_delivery"
        try:
            result = router.complete(Request(
                task="extract_food" if food else "extract_gst",
                prompt=load_prompt("extract_food" if food else "extract_gst", settings.prompts_dir),
                values={"document": text}, is_synthetic=True, tier=2, schema=FoodOut if food else GstOut,
                schema_version=SCHEMA_VERSION, escalate=True, use_cache=False,
            ))  # fmt: skip
        except LlmUnavailable as exc:
            failures.append(f"{label['id']}: {exc.reasons[-1] if exc.reasons else exc}")
            continue
        models_used[result.model] += 1
        assert result.data is not None
        out = (FoodOut if food else GstOut).model_validate(result.data)
        bill = to_food_bill(out) if isinstance(out, FoodOut) else to_gst_invoice(out)
        repair_gstins(bill)
        scores = compare(label["fields"], json.loads(bill.model_dump_json()))
        for k, ok in scores.items():
            per_field[k].append(ok)
        per_render[label["render"]].append(sum(scores.values()) / len(scores))
        secs.append(time.monotonic() - started)
        print(
            f"[{n}/{len(entries)}] {label['id']} {label['render']}: {sum(scores.values())}/{len(scores)} fields",
            flush=True,
        )

    usage = router.month_usage()
    report = {
        "set": args.set + (" (smoke)" if args.smoke else ""),
        "bills": len(entries),
        "models": dict(models_used),
        "prompt_versions": {
            "food": load_prompt("extract_food", settings.prompts_dir).id,
            "gst": load_prompt("extract_gst", settings.prompts_dir).id,
        },  # fmt: skip
        "classification_accuracy": round(classify_ok / max(len(entries), 1), 3),
        "field_accuracy": {k: round(sum(v) / len(v), 3) for k, v in sorted(per_field.items())},
        "bill_accuracy_by_render": {
            k: round(statistics.mean(v), 3) for k, v in sorted(per_render.items())
        },
        "extraction_failures": failures,
        "median_seconds_per_bill": round(statistics.median(secs), 2) if secs else None,
        "cost_paise": usage["cost_paise"],
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
