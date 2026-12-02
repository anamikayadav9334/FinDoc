"""M8: typing the key fields when a bill can't be read automatically."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.api.app import create_app
from backend.tests.test_jobs import make_settings, worker
from backend.tests.test_read import MODELS

pytestmark = pytest.mark.full_pipeline


def test_manual_entry_for_unreadable_bill(tmp_path: Path) -> None:
    settings = make_settings(
        tmp_path,
        findoc_mode="demo",
        ocr_models_dir=MODELS,
        gemini_api_key="k",
        ai_retry_delays_s=[],
    )
    with TestClient(create_app(settings, frontend_dist=tmp_path / "none")) as c:

        def down(**kw: Any) -> Any:
            raise ConnectionError("offline")

        c.app.state.llm.transport = down  # type: ignore[attr-defined]
        sid = c.get("/api/samples").json()[1]["id"]
        doc_id = c.post(f"/api/samples/{sid}/process").json()["id"]
        worker(c).run_pending()
        draft = c.get(f"/api/documents/{doc_id}/review").json()
        assert draft["prefilled"] and draft["fields"]["total"] > 0  # rules-only draft
        # A pre-filled draft is never confirmed as-is: the user must send the checked fields.
        assert c.post(f"/api/documents/{doc_id}/confirm", json={}).status_code == 422
        typed = {
            "seller_name": "Typed Traders", "seller_gstin": "27AAPFU0939F1ZV", "buyer_name": "Me",
            "invoice_no": "T/1", "invoice_date": "2026-11-02", "taxable_value": 100000,
            "igst": 18000, "total": 118000,
            "lines": [{"description": "Paper", "quantity": "10", "unit_price": 10000, "amount": 100000, "gst_rate": "18"}],
        }  # fmt: skip
        no_type = c.post(f"/api/documents/{doc_id}/confirm", json={"fields": typed})
        assert no_type.status_code in (200, 422)
        r = c.post(
            f"/api/documents/{doc_id}/confirm", json={"doc_type": "gst_invoice", "fields": typed}
        )
        assert r.status_code == 200 and r.json()["document"]["status"] == "confirmed"
        assert r.json()["fields"]["seller_name"] == "Typed Traders"
