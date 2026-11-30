"""Reading eval (M3): does the extracted text contain the bill's key values?

    uv run python -m evals.read_eval samples
    uv run python -m evals.read_eval golden [--smoke]

For each bill, key values from its label (totals, GSTIN, order/invoice number, vendor)
are looked for in the page text, ignoring spaces and case (OCR spacing varies).
"""

from __future__ import annotations

import argparse
import json
import statistics
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

from backend.adapters.ocr.models import ensure_models
from backend.core.money import format_inr
from backend.core.pipeline.intake import FileKind, IntakeLimits, inspect, sniff
from backend.worker.read_task import PageRead, ReadConfig, read_image, read_pdf_page

ROOT = Path(__file__).resolve().parents[1]
SETS = {"samples": ROOT / "samples", "golden": ROOT / "evals" / "golden" / "synthetic"}
LIMITS = IntakeLimits(20 * 1_048_576, 10, 40_000_000)


def key_values(label: dict[str, Any]) -> dict[str, str]:
    f = label["fields"]
    if label["doc_type"] == "food_delivery":
        keys = {
            "total": format_inr(f["total"]),
            "item_total": format_inr(f["item_total"]),
            "order_id": f["order_id"],
            "gstin": f["restaurant_gstin"],
            "vendor": f["restaurant_name"],
        }
    else:
        keys = {
            "total": format_inr(f["total"]),
            "taxable": format_inr(f["taxable_value"]),
            "invoice_no": f["invoice_no"],
            "gstin": f["seller_gstin"],
            "vendor": f["seller_name"],
        }
    return {k: v for k, v in keys.items() if v}


def norm(s: str) -> str:
    return "".join(s.split()).lower()


def read_file(path: Path, cfg: ReadConfig) -> list[PageRead]:
    data = path.read_bytes()
    kind = sniff(data[:32])
    assert kind is not None
    if kind is FileKind.PDF:
        pages = inspect(data, kind, LIMITS).pages
        return [read_pdf_page(data, i, cfg) for i in range(pages)]
    return [read_image(data, kind, cfg)]


def run(set_name: str, smoke: bool, render: str | None = None) -> dict[str, Any]:
    root = SETS[set_name]
    manifest = json.loads((root / "manifest.json").read_text())
    models = ROOT / "models"
    cfg = ReadConfig(
        dpi=200, models_dir=models if ensure_models(models) else None, hard_scan_confidence=0.8
    )
    by_render: dict[str, dict[str, Any]] = defaultdict(
        lambda: {"n": 0, "found": 0, "keys": 0, "conf": [], "hard": 0, "secs": [], "empty": 0}
    )
    by_key: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    misses: list[str] = []
    for entry in manifest["bills"]:
        if (smoke and not entry.get("smoke")) or (render and entry["render"] != render):
            continue
        label = json.loads((root / entry["label"]).read_text())
        t = time.perf_counter()
        pages = read_file(root / label["file"], cfg)
        secs = time.perf_counter() - t
        text = norm("\n".join(p.text for p in pages))
        r = by_render[label["render"]]
        r["n"] += 1
        r["secs"].append(secs)
        r["empty"] += int(not text)
        r["hard"] += int(any(p.hard_scan for p in pages))
        r["conf"] += [p.ocr_confidence for p in pages if p.ocr_confidence is not None]
        for k, v in key_values(label).items():
            hit = norm(v) in text
            r["keys"] += 1
            r["found"] += int(hit)
            by_key[k][0] += int(hit)
            by_key[k][1] += 1
            if not hit and len(misses) < 15:
                misses.append(f"{label['id']} ({label['render']}): {k}={v!r}")

    report = {
        "set": set_name + (" (smoke)" if smoke else ""),
        "by_render": {
            name: {
                "bills": r["n"],
                "key_value_recall": round(r["found"] / max(r["keys"], 1), 3),
                "mean_ocr_confidence": round(statistics.mean(r["conf"]), 3) if r["conf"] else None,
                "hard_scan_bills": r["hard"],
                "bills_with_no_text": r["empty"],
                "median_seconds": round(statistics.median(r["secs"]), 2),
            }
            for name, r in sorted(by_render.items())
        },
        "by_key": {k: round(a / b, 3) for k, (a, b) in sorted(by_key.items())},
        "example_misses": misses,
    }
    return report


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("set", choices=sorted(SETS))
    parser.add_argument("--smoke", action="store_true", help="only the 40-bill smoke subset")
    parser.add_argument("--render", choices=["pdf_text", "pdf_image", "photo"])
    args = parser.parse_args()
    print(json.dumps(run(args.set, args.smoke, args.render), indent=2))


if __name__ == "__main__":
    main()
