"""M6: classify and extract."""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from backend.adapters.db.models import Check, Extraction, LlmCall
from backend.api.app import create_app
from backend.core.gstin import repair_gstin, validate_gstin
from backend.core.pipeline.classify import classify_rules
from backend.core.pipeline.extract import boxes_to_redact, ground_confidence, redact_image
from backend.core.schemas import FoodBill, GstInvoice
from backend.core.schemas.extraction import FoodOut, GstOut, to_food_bill, to_gst_invoice
from backend.tests.test_jobs import REPO, make_settings, worker
from backend.tests.test_read import MODELS, SAMPLES
from backend.worker.read_task import ReadConfig, read_pdf_page
from evals.generator.build import GOLDEN_PLAN, build_dataset
from evals.generator.render import render_text_pdf

PROMPTS = REPO / "prompts"


def rupees(paise: int) -> float:
    return paise / 100


def label_to_model_json(fields: dict[str, Any]) -> dict[str, Any]:
    """What a perfect model would answer: the label, in rupees."""
    money = {
        "item_total", "packaging_fee", "delivery_fee", "delivery_fee_gst", "platform_fee",
        "platform_fee_gst", "food_gst", "discount", "total", "taxable_value", "cgst", "sgst", "igst",
    }  # fmt: skip
    out: dict[str, Any] = {}
    for k, v in fields.items():
        if k in money:
            out[k] = rupees(v)
        elif k in ("items", "lines"):
            out[k] = [
                {**ln, "amount": rupees(ln["amount"]),
                 "unit_price": rupees(ln["unit_price"]) if ln["unit_price"] is not None else None}
                for ln in v
            ]  # fmt: skip
        elif k == "extra_charges":
            out[k] = [{**c, "amount": rupees(c["amount"])} for c in v]
        else:
            out[k] = v
    out["confidence"] = {"total": 0.99}
    return out


class LabelModel:
    """Fake model: finds which sample the prompt is about and answers from its label."""

    def __init__(self) -> None:
        self.labels = [json.loads(p.read_text()) for p in (SAMPLES / "labels").glob("*.json")]
        self.calls: list[dict[str, Any]] = []

    def __call__(self, **kw: Any) -> Any:
        self.calls.append(kw)
        content = kw["messages"][1]["content"]
        text = content if isinstance(content, str) else content[0]["text"]
        doc = text.rsplit('"""', 2)[-2]  # the bill (after the examples)
        if '"doc_type"' in text and "Classify" in text:
            answer: dict[str, Any] = {"doc_type": "gst_invoice", "confidence": 0.6}
        else:
            squashed = re.sub(r"\s", "", doc)
            lab = next(
                (lab for lab in self.labels
                 if (lab["fields"].get("order_id") or lab["fields"].get("invoice_no") or "~") in squashed),
                None,
            )  # fmt: skip
            answer = label_to_model_json(lab["fields"]) if lab else {}
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(answer)))],
            usage=SimpleNamespace(prompt_tokens=900, completion_tokens=300),
        )


# ---------------------------------------------------------------- classify


def test_rules_classify_golden_text_bills_without_a_model() -> None:
    cfg = ReadConfig(dpi=200, models_dir=MODELS, hard_scan_confidence=0.8)
    wrong, unsure = [], 0
    for doc in build_dataset(GOLDEN_PLAN, 20251122)[:120]:
        text = read_pdf_page(render_text_pdf(doc), 0, cfg).text
        decision = classify_rules(text)
        if decision.doc_type is None:
            unsure += 1
        elif decision.doc_type != doc.doc_type:
            wrong.append(doc.id)
    assert wrong == []
    assert unsure == 0  # every layout has strong signals: no model needed


@pytest.mark.parametrize(
    "text",
    [
        "HDFC Bank Account Statement\nOpening balance 10,000.00\nNEFT credit 5,000.00",
        "Dear Sir, please find the meeting notes attached.",
        "",
    ],
)
def test_unrelated_documents_are_unsupported(text: str) -> None:
    assert classify_rules(text).doc_type == "unsupported"


def test_real_platform_names_are_strong_signals() -> None:
    assert (
        classify_rules("Swiggy\nOrder ID: 123\nItem Total 300.00\nDelivery partner fee 30").doc_type
        == "food_delivery"
    )
    assert (
        classify_rules(
            "TAX INVOICE\nInvoice No: A/12\nHSN 8443\nTaxable Value 100\nIGST 18"
        ).doc_type
        == "gst_invoice"
    )


# ---------------------------------------------------------------- schemas, examples, conversion


def test_prompt_examples_are_valid_and_consistent() -> None:
    for name, model in (("extract_food_v1.md", FoodOut), ("extract_gst_v1.md", GstOut)):
        text = (PROMPTS / name).read_text()
        examples = re.findall(r"^JSON:\n(\{.*\})$", text, re.M)
        assert len(examples) == 2
        for raw in examples:
            out = model.model_validate(json.loads(raw))
            bill = to_food_bill(out) if isinstance(out, FoodOut) else to_gst_invoice(out)
            if isinstance(bill, FoodBill):
                parts = (bill.item_total + bill.packaging_fee + bill.delivery_fee + bill.delivery_fee_gst
                         + bill.platform_fee + bill.platform_fee_gst + sum(c.amount for c in bill.extra_charges)
                         + bill.food_gst - bill.discount)  # fmt: skip
                assert parts == bill.total
                assert validate_gstin(bill.restaurant_gstin or "").valid
            else:
                assert bill.taxable_value == sum(ln.amount for ln in bill.lines)
                assert bill.taxable_value + bill.cgst + bill.sgst + bill.igst == bill.total


def test_rupees_to_paise_conversion() -> None:
    out = FoodOut.model_validate({
        "platform": "X", "restaurant_name": "Y", "order_id": "1", "bill_date": "2026-01-03",
        "items": [{"description": "Dosa", "quantity": 2, "unit_price": 0.1, "amount": 0.2}],
        "item_total": "1,234.55".replace(",", ""), "food_gst": 61.73, "food_gst_rate": 5,
        "discount": -50, "total": 1246.28,
    })  # fmt: skip
    bill = to_food_bill(out)
    assert bill.item_total == 123455 and bill.items[0].amount == 20 and bill.total == 124628
    assert bill.discount == 5000  # minus sign removed
    assert bill.food_gst_rate == Decimal(5)


# ---------------------------------------------------------------- GSTIN repair, grounding


@pytest.mark.parametrize(
    ("ocr", "truth"),
    [
        ("07HCYCM972iR1ZW", "07HCYCM9721R1ZW"),
        ("29DFFCG6895UIZU", "29DFFCG6895U1ZU"),
        ("19BPZFD831212ZW", "19BPZFD8312I2ZW"),
        ("27AAPFUO939F1ZV", "27AAPFU0939F1ZV"),
        ("27AAPFU0939F1ZV", "27AAPFU0939F1ZV"),
    ],
)
def test_gstin_repair_from_m3_ocr_misses(ocr: str, truth: str) -> None:
    assert repair_gstin(ocr) == truth


def test_gstin_repair_refuses_guesses() -> None:
    assert repair_gstin("29DFFCG6895Ul") is None  # too short
    assert repair_gstin("27AAPFU0939F1ZA") is None  # genuinely wrong check digit


def test_confidence_capped_when_value_not_in_text() -> None:
    bill = GstInvoice(
        seller_name="Metro Mart", seller_gstin="27AAPFU0939F1ZV", buyer_name="B",
        invoice_no="MM/1", invoice_date="2026-01-01", lines=[], taxable_value=100000,
        total=118000,
    )  # fmt: skip
    text = "Metro Mart GSTIN 27AAPFU0939F1ZV Invoice MM/1 Taxable 1,000.00"
    conf = ground_confidence(bill, text, {"total": 0.99, "seller_gstin": 0.97})
    assert conf["seller_gstin"] == 0.97 and conf["taxable_value"] == 0.9
    assert conf["total"] == 0.5  # 1,180.00 is not printed anywhere


# ---------------------------------------------------------------- redaction for hard scans


def test_redaction_blacks_out_personal_segments_only() -> None:
    lines = [
        {"segments": [{"text": "Customer: Riya Shah", "box": [10, 10, 200, 30]}]},
        {"segments": [{"text": "+91 98765 43210", "box": [10, 40, 200, 60]}]},
        {"segments": [{"text": "Total 1,180.00", "box": [10, 70, 200, 90]}]},
        {"segments": [{"text": "GSTIN 27AAPFU0939F1ZV", "box": [10, 100, 200, 120]}]},
    ]
    boxes = boxes_to_redact(lines, ["Riya Shah"])
    assert boxes == [[10, 10, 200, 30], [10, 40, 200, 60]]
    img = np.full((140, 220, 3), 255, np.uint8)
    ok, jpg = cv2.imencode(".jpg", img)
    out = cv2.imdecode(
        np.frombuffer(redact_image(jpg.tobytes(), boxes), np.uint8), cv2.IMREAD_COLOR
    )
    assert out[20, 100].mean() < 30 and out[50, 100].mean() < 30  # blacked out
    assert out[80, 100].mean() > 220  # total untouched


# ---------------------------------------------------------------- full pipeline


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    settings = make_settings(
        tmp_path, findoc_mode="demo", ocr_models_dir=MODELS, gemini_api_key="k"
    )
    with TestClient(create_app(settings, frontend_dist=tmp_path / "none")) as c:
        yield c


@pytest.mark.full_pipeline
def test_samples_classified_and_extracted(client: TestClient) -> None:
    c = client
    model = LabelModel()
    c.app.state.llm.transport = model  # type: ignore[attr-defined]
    for s in c.get("/api/samples").json():
        c.post(f"/api/samples/{s['id']}/process")
    worker(c).run_pending()
    sessions = c.app.state.sessions  # type: ignore[attr-defined]
    with sessions() as s:
        rows = {e.document_id: e for e in s.scalars(select(Extraction))}
        logged = s.scalars(select(LlmCall).where(LlmCall.status == "ok")).all()
    # Every model call was recorded in the usage log (no lock waits dropped it).
    assert len(logged) == len(model.calls)
    for d in c.get("/api/documents").json():
        stem = d["filename"].rsplit(".", 1)[0]
        label = json.loads((SAMPLES / "labels" / f"{stem}.json").read_text())
        if label["duplicate_of"] is None or d["status"] != "duplicate_file":
            assert d["status"] in ("ready", "needs_review"), (
                d["filename"],
                d["status"],
                d["status_reason"],
            )
            ex = rows[d["id"]]
            assert ex.status == "ok" and ex.prompt_version.startswith("extract_")
            fields = json.loads(ex.fields_json)
            assert fields == label["fields"], d["filename"]
            conf = json.loads(ex.confidence_json)
            assert all(0 <= v <= 1 for v in conf.values())
            # M7 end to end: stored check results equal the label's expected checks.
            with sessions() as s:
                got = {
                    c.rule_id: c.result
                    for c in s.scalars(select(Check).where(Check.document_id == d["id"]))
                }
            assert got == label["expected_checks"], d["filename"]
            if any(v == "fail" for v in got.values()):
                assert d["status"] == "needs_review"
    # Text-layer bills classify by rules: no classify call to the model.
    prompts_sent = [call["messages"][1]["content"] for call in model.calls]
    texts = [p if isinstance(p, str) else p[0]["text"] for p in prompts_sent]
    assert not any(t.startswith("# Classify") for t in texts)
    assert all("[PHONE_" in t or "[NAME_" in t or "[EMAIL_" in t for t in texts)  # masked text only


@pytest.mark.full_pipeline
def test_no_model_available_means_needs_manual(tmp_path: Path) -> None:
    settings = make_settings(
        tmp_path, findoc_mode="demo", ocr_models_dir=MODELS, gemini_api_key="k"
    )
    with TestClient(create_app(settings, frontend_dist=tmp_path / "none")) as c:

        def down(**kw: Any) -> Any:
            raise ConnectionError("offline")

        c.app.state.llm.transport = down  # type: ignore[attr-defined]
        sid = c.get("/api/samples").json()[0]["id"]
        c.post(f"/api/samples/{sid}/process")
        w = worker(c)
        w.run_pending()
        # AI offline: wait and retry automatically (spec section 17), not manual entry yet.
        d = c.get("/api/documents").json()[0]
        assert d["status"] == "waiting_for_ai" and "try again at" in d["status_reason"]
        from sqlalchemy import update

        from backend.adapters.db.models import Job, utcnow

        sessions = c.app.state.sessions  # type: ignore[attr-defined]
        for _ in range(len(settings.ai_retry_delays_s)):  # every retry fails too
            with sessions.begin() as s:
                s.execute(update(Job).values(run_after=utcnow()))
            w.run_pending()
        d = c.get("/api/documents").json()[0]
        assert d["status"] == "needs_manual" and "filled in" in d["status_reason"]
        # The AI was down, so plain rules pre-filled the form from the bill text.
        label = json.loads((REPO / "samples" / "labels" / "food-001.json").read_text())["fields"]
        r = c.get(f"/api/documents/{d['id']}/review").json()
        assert {"total", "item_total", "order_id", "bill_date"} <= set(r["prefilled"])
        for key in ("total", "item_total", "order_id", "restaurant_gstin"):
            assert r["fields"][key] == label[key], key
        assert all(r["confidence"][k] < r["review_confidence"] for k in r["prefilled"])
        assert r["checks"] == []  # nothing is checked or confirmed until the user confirms


def test_food_gst_printed_as_halves_counts_as_found() -> None:
    from datetime import date

    from backend.core.schemas import LineItem

    bill = FoodBill(
        platform="QuickBite", restaurant_name="R", order_id="QB1", bill_date=date(2026, 1, 1),
        items=[LineItem(description="x", amount=34900)], item_total=34900, food_gst=1746,
        food_gst_rate=Decimal(5), total=36646,
    )  # fmt: skip
    text = (
        "Item Total Rs. 349.00\nCGST (2.5%) Rs. 8.73\nSGST (2.5%) Rs. 8.73\nGrand Total Rs. 366.46"
    )
    assert ground_confidence(bill, text, {"food_gst": 0.97})["food_gst"] == 0.97
