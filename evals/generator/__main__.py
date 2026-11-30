"""Build synthetic bill sets.

    uv run python -m evals.generator golden    # 300 bills -> evals/golden/synthetic/
    uv run python -m evals.generator samples   # 20 bills  -> samples/
    uv run python -m evals.generator all

Output: <dir>/files/<id>.<pdf|jpg>, <dir>/labels/<id>.json, <dir>/manifest.json.
The same seed always produces the same labels and PDFs.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import shutil
from pathlib import Path
from typing import Any

from backend.core.schemas import SCHEMA_VERSION
from evals.generator.build import (
    DELIVERY_GST_FROM,
    GOLDEN_PLAN,
    HOME_STATE,
    SAMPLES_PLAN,
    Doc,
    Plan,
    build_dataset,
    pick_smoke,
)
from evals.generator.render import render

ROOT = Path(__file__).resolve().parents[2]
GENERATOR_VERSION = "1"

SETS: dict[str, tuple[Plan, int, Path]] = {
    "golden": (GOLDEN_PLAN, 20251122, ROOT / "evals" / "golden" / "synthetic"),
    "samples": (SAMPLES_PLAN, 777, ROOT / "samples"),
}


def label_of(doc: Doc, file: Path, sha256: str) -> dict[str, Any]:
    return {
        "id": doc.id,
        "file": f"files/{file.name}",
        "sha256": sha256,
        "is_synthetic": True,
        "doc_type": doc.doc_type,
        "layout": doc.layout,
        "render": doc.render,
        "render_params": doc.render_params,
        "schema_version": SCHEMA_VERSION,
        "generator_version": GENERATOR_VERSION,
        "fields": doc.bill.model_dump(mode="json"),
        "errors": doc.errors,
        "duplicate_of": doc.duplicate_of.id if doc.duplicate_of else None,
        "expected_checks": doc.expected_checks(),
        "pii": doc.pii,
        "smoke": doc.smoke,
    }


def build_set(name: str, out: Path | None = None, size: int | None = None) -> Path:
    plan, seed, default_out = SETS[name]
    out = out or default_out
    docs = build_dataset(plan, seed)
    if name == "golden":
        pick_smoke(docs, seed)
    if size is not None:
        docs = docs[:size]

    for sub in ("files", "labels"):
        shutil.rmtree(out / sub, ignore_errors=True)
        (out / sub).mkdir(parents=True)

    rng = random.Random(seed + 1)
    entries = []
    for doc in docs:
        path = render(doc, out / "files", rng)
        sha = hashlib.sha256(path.read_bytes()).hexdigest()
        label = label_of(doc, path, sha)
        (out / "labels" / f"{doc.id}.json").write_text(json.dumps(label, indent=2) + "\n")
        entries.append({k: label[k] for k in ("id", "file", "doc_type", "render", "errors", "duplicate_of", "smoke")}
                       | {"label": f"labels/{doc.id}.json"})  # fmt: skip

    manifest = {
        "set": name,
        "seed": seed,
        "generator_version": GENERATOR_VERSION,
        "schema_version": SCHEMA_VERSION,
        "count": len(entries),
        "notes": {
            "order": "Process bills in this order: duplicate and history checks depend on it.",
            "home_state": HOME_STATE,
            "delivery_fee_gst_from": DELIVERY_GST_FROM.isoformat(),
            "is_synthetic": "All bills are fake. Names, phones, GSTINs and businesses are invented.",
        },
        "bills": entries,
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return out


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("set", choices=[*SETS, "all"])
    args = parser.parse_args()
    for name in SETS if args.set == "all" else [args.set]:
        out = build_set(name)
        manifest = json.loads((out / "manifest.json").read_text())
        print(f"{name}: {manifest['count']} bills -> {out.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
