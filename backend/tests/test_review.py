"""M8: review, confirm/fix, bills list, dashboard, corrections."""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from backend.adapters.db.models import Bill, BillLine, Correction
from backend.api.app import create_app
from backend.core.pipeline.highlight import find, variants
from backend.tests.test_extract import LabelModel
from backend.tests.test_jobs import make_settings, worker
from backend.tests.test_read import MODELS, SAMPLES

pytestmark = pytest.mark.full_pipeline


@pytest.fixture(scope="module")
def processed(tmp_path_factory: pytest.TempPathFactory) -> Iterator[TestClient]:
    """All 20 samples processed once (fake model answering from labels)."""
    tmp = tmp_path_factory.mktemp("m8")
    settings = make_settings(tmp, findoc_mode="demo", ocr_models_dir=MODELS, gemini_api_key="k")
    with TestClient(create_app(settings, frontend_dist=tmp / "none")) as c:
        c.app.state.llm.transport = LabelModel()  # type: ignore[attr-defined]
        for s in c.get("/api/samples").json():
            c.post(f"/api/samples/{s['id']}/process")
        worker(c).run_pending()
        yield c


def by_file(c: TestClient) -> dict[str, dict[str, Any]]:
    return {d["filename"]: d for d in c.get("/api/documents").json()}


def label(filename: str) -> dict[str, Any]:
    out: dict[str, Any] = json.loads(
        (SAMPLES / "labels" / f"{filename.rsplit('.', 1)[0]}.json").read_text()
    )
    return out


def test_review_payload_with_highlights_and_checks(processed: TestClient) -> None:
    doc = by_file(processed)["food-001.pdf"]  # wrong food GST, text PDF
    r = processed.get(f"/api/documents/{doc['id']}/review").json()
    assert r["fields"]["order_id"] == label("food-001.pdf")["fields"]["order_id"]
    assert r["checks"][0]["result"] == "fail" and r["checks"][0]["rule_id"] == "food_gst"
    assert r["checks"][0]["overcharge_paise"] > 0  # charged more GST than due
    for key in ("total", "order_id", "restaurant_gstin", "item_total", "food_gst"):
        assert r["highlights"].get(key), key
    page = r["pages"][0]
    for box in r["highlights"]["total"]:
        x0, y0, x1, y1 = box["box"]
        assert 0 <= x0 < x1 <= page["width"] and 0 <= y0 < y1 <= page["height"]
    assert "[NAME_1]" in page["masked_text"] or "[PHONE_1]" in page["masked_text"]


def test_recheck_reflects_edits_without_saving(processed: TestClient) -> None:
    doc = by_file(processed)["food-001.pdf"]
    r = processed.get(f"/api/documents/{doc['id']}/review").json()
    fixed = dict(r["fields"])
    base = fixed["item_total"] + fixed["packaging_fee"]
    fixed["food_gst"] = 2 * round(base * 0.025)
    fixed["total"] = r["fields"]["total"] - r["fields"]["food_gst"] + fixed["food_gst"]
    checks = processed.post(f"/api/documents/{doc['id']}/recheck", json={"fields": fixed}).json()
    assert {c["rule_id"]: c["result"] for c in checks}["food_gst"] == "pass"
    again = processed.get(f"/api/documents/{doc['id']}/review").json()
    assert again["fields"]["food_gst"] == r["fields"]["food_gst"]  # nothing saved
    bad = processed.post(
        f"/api/documents/{doc['id']}/recheck", json={"fields": {**fixed, "total": "lots"}}
    )
    assert bad.status_code == 422


def test_confirm_with_fix_saves_bill_lines_and_corrections(processed: TestClient) -> None:
    doc = by_file(processed)["gst-008.pdf"]  # line-math error
    r = processed.get(f"/api/documents/{doc['id']}/review").json()
    fields = json.loads(json.dumps(r["fields"]))
    fields["seller_name"] = fields["seller_name"] + " (corrected)"
    out = processed.post(
        f"/api/documents/{doc['id']}/confirm", json={"fields": fields, "dismissed": ["line_math"]}
    )
    assert out.status_code == 200
    body = out.json()
    assert body["document"]["status"] == "confirmed"
    assert any(c["rule_id"] == "line_math" and c["dismissed"] for c in body["checks"])
    sessions = processed.app.state.sessions  # type: ignore[attr-defined]
    with sessions() as s:
        bill = s.scalar(select(Bill).where(Bill.document_id == doc["id"]))
        assert (
            bill is not None
            and bill.vendor.endswith("(corrected)")
            and bill.doc_type == "gst_invoice"
        )
        assert bill.total == fields["total"]
        lines = s.scalars(select(BillLine).where(BillLine.bill_id == bill.id)).all()
        assert {ln.kind for ln in lines} >= {"item", "tax"}
        corr = s.scalars(select(Correction).where(Correction.document_id == doc["id"])).all()
        assert [c.field for c in corr] == ["seller_name"]


def test_bulk_confirm_only_accepts_all_correct_bills(processed: TestClient) -> None:
    rows = processed.get("/api/bills").json()
    ready = [r["id"] for r in rows if r["status"] == "ready"]
    review = [r["id"] for r in rows if r["status"] == "needs_review"]
    assert ready and review
    res = processed.post("/api/documents/bulk-confirm", json={"ids": ready[:2] + review[:1]}).json()
    assert res["confirmed"] == ready[:2] and res["skipped"] == review[:1]


def test_bills_list_filters(processed: TestClient) -> None:
    allrows = processed.get("/api/bills").json()
    assert len(allrows) == 20
    gst = processed.get("/api/bills", params={"doc_type": "gst_invoice"}).json()
    assert gst and all(r["doc_type"] == "gst_invoice" for r in gst)
    vendor = next(r["vendor"] for r in allrows if r["vendor"])
    hits = processed.get("/api/bills", params={"q": vendor[:6].lower()}).json()
    assert hits and all(
        vendor[:6].lower() in (r["vendor"] or "").lower()
        or vendor[:6].lower() in r["filename"].lower()
        for r in hits
    )
    month = next(r["bill_date"][:7] for r in allrows if r["bill_date"])
    assert all(
        r["bill_date"].startswith(month)
        for r in processed.get("/api/bills", params={"month": month}).json()
    )
    problems = [r for r in allrows if r["problems"]]
    assert problems and all(r["status"] in ("needs_review", "confirmed") for r in problems)


def test_dashboard_totals_come_from_confirmed_bills_only(processed: TestClient) -> None:
    d = processed.get("/api/dashboard").json()
    sessions = processed.app.state.sessions  # type: ignore[attr-defined]
    with sessions() as s:
        confirmed = [b for b in s.scalars(select(Bill)) if f"{b.bill_date:%Y-%m}" == d["month"]]
    assert d["bills"] == len(confirmed)
    assert d["spent"] == sum(b.total for b in confirmed)
    assert d["needs_check_total"] >= 1 and d["needs_check"][0]["top_issue"]
    assert d["overcharge_paise"] > 0


def test_corrections_export_is_masked(processed: TestClient) -> None:
    out = processed.get("/api/corrections/export")
    assert "attachment" in out.headers["content-disposition"]
    cases = out.json()["cases"]
    assert cases and cases[0]["corrected"][0]["field"] == "seller_name"
    pii = [
        v
        for f in (SAMPLES / "labels").glob("*.json")
        for v in json.loads(f.read_text())["pii"].values()
    ]
    blob = json.dumps(cases)
    assert not [v for v in pii if v in blob]


def test_delete_removes_confirmed_bill(processed: TestClient) -> None:
    doc = by_file(processed)["gst-008.pdf"]
    assert processed.delete(f"/api/documents/{doc['id']}").status_code == 204
    sessions = processed.app.state.sessions  # type: ignore[attr-defined]
    with sessions() as s:
        assert s.scalar(select(Bill).where(Bill.document_id == doc["id"])) is None
        assert s.scalars(select(Correction).where(Correction.document_id == doc["id"])).all() == []


def test_highlight_finder_exact_then_fuzzy() -> None:
    pages = [{"page_no": 1, "lines": [
        {"segments": [{"text": "Grand Total", "box": [0, 0, 10, 10]}, {"text": "Rs. 1,234.50", "box": [50, 0, 90, 10]}]},
        {"segments": [{"text": "GSTIN 27AAPFU0939F1ZY", "box": [0, 20, 90, 30]}]},
    ]}]  # fmt: skip
    assert find(variants(123450, True), pages) == [{"page_no": 1, "box": [50, 0, 90, 10]}]
    assert find(["27AAPFU0939F1ZV"], pages) == [
        {"page_no": 1, "box": [0, 20, 90, 30]}
    ]  # 1 char off
    assert find(["Nowhere Ltd"], pages) == []
