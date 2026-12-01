"""Run FinDoc for UI development with a stand-in AI that answers from the sample labels.

    uv run python scripts/dev_fake_ai.py            # http://127.0.0.1:8000

Demo mode, sample (fake) bills only. Nothing is sent to any AI service, so no API key
or quota is used. Never use this for real bills: it only knows the shipped samples.
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import uvicorn

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.api.app import create_app  # noqa: E402
from backend.config import Settings  # noqa: E402

MONEY = {
    "item_total", "packaging_fee", "delivery_fee", "delivery_fee_gst", "platform_fee",
    "platform_fee_gst", "food_gst", "discount", "total", "taxable_value", "cgst", "sgst", "igst",
}  # fmt: skip


def _rupees(fields: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in fields.items():
        if k in MONEY:
            out[k] = v / 100
        elif k in ("items", "lines"):
            out[k] = [{**ln, "amount": ln["amount"] / 100,
                       "unit_price": None if ln["unit_price"] is None else ln["unit_price"] / 100} for ln in v]  # fmt: skip
        elif k == "extra_charges":
            out[k] = [{**c, "amount": c["amount"] / 100} for c in v]
        else:
            out[k] = v
    return out | {"confidence": {"total": 0.98}}


ASK_SQL = [
    (
        "overcharge",
        "SELECT bill_date, vendor, bill_no, message FROM v_issues WHERE result = 'fail' AND status = 'open' ORDER BY bill_date DESC",
    ),
    (
        "vendor",
        "SELECT vendor, bills, total_paise FROM v_vendors ORDER BY total_paise DESC LIMIT 5",
    ),
    ("gst", "SELECT SUM(gst_paise) AS gst_paise, COUNT(*) AS bills FROM v_tax"),
    (
        "fee",
        "SELECT platform, COUNT(*) AS orders, SUM(delivery_fee_paise + platform_fee_paise + packaging_paise + extra_charges_paise) AS fees_paise FROM v_fees GROUP BY platform",
    ),
    (
        "food",
        "SELECT SUM(total_paise) AS spent_paise, COUNT(*) AS bills FROM v_bills WHERE doc_type = 'food_delivery'",
    ),
]


def _ask_sql(question: str) -> str:
    """Stand-in for the model: picks a query by keyword (dates are ignored here)."""
    for word, sql in ASK_SQL:
        if word in question:
            return sql
    return "SELECT SUM(total_paise) AS spent_paise, COUNT(*) AS bills FROM v_bills"


class SampleLabelAI:
    def __init__(self) -> None:
        self.labels = [
            json.loads(p.read_text()) for p in (ROOT / "samples" / "labels").glob("*.json")
        ]

    def __call__(self, **kw: Any) -> Any:
        content = kw["messages"][1]["content"]
        text = content if isinstance(content, str) else content[0]["text"]
        doc = re.sub(r"\s", "", text.rsplit('"""', 2)[-2])
        if text.startswith("# Connection test"):
            answer = {"ok": True, "words": 9}
        elif text.startswith("# Ask FinDoc"):
            q = text.rsplit('"""', 2)[-2].lower()
            answer = {"sql": _ask_sql(q)}
        elif text.startswith("# Classify"):
            answer: dict[str, Any] = {"doc_type": "gst_invoice", "confidence": 0.6}
        else:
            lab = next((lb for lb in self.labels
                        if (lb["fields"].get("order_id") or lb["fields"].get("invoice_no") or "~") in doc), None)  # fmt: skip
            answer = _rupees(lab["fields"]) if lab else {}
        msg = SimpleNamespace(content=json.dumps(answer))
        return SimpleNamespace(
            choices=[SimpleNamespace(message=msg)],
            usage=SimpleNamespace(prompt_tokens=0, completion_tokens=0),
        )


def main() -> None:
    os.chdir(ROOT)
    settings = Settings(
        _env_file=None,
        findoc_mode="demo",
        gemini_api_key="stand-in",
        findoc_data_dir=Path(os.environ.get("FINDOC_DATA_DIR", ROOT / "findoc-data-dev")),
    )  # type: ignore[call-arg]
    app = create_app(settings)

    @app.middleware("http")
    async def use_stand_in(request: Any, call_next: Any) -> Any:
        request.app.state.llm.transport = AI
        return await call_next(request)

    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("PORT", "8000")))


AI = SampleLabelAI()

if __name__ == "__main__":
    main()
