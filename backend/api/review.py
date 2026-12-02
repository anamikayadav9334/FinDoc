"""Bill review, confirm/fix, bills list, dashboard and corrections export."""

from __future__ import annotations

import json
from collections import defaultdict
from datetime import date
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from backend.adapters.db.models import (
    AuditLog,
    Bill,
    BillLine,
    Check,
    Correction,
    Document,
    Extraction,
    Page,
    utcnow,
)
from backend.adapters.rules_files import load_ruleset
from backend.config import Settings
from backend.core.bills import corrections, money_value, summarize
from backend.core.pipeline.highlight import highlights
from backend.core.rules.engine import CheckResult, run_checks
from backend.core.schemas import FoodBill, GstInvoice
from backend.worker.pipeline import DocStatus, bill_from_json, history_for

router = APIRouter(prefix="/api")

DocType = Literal["food_delivery", "gst_invoice"]
REVIEWABLE = {DocStatus.READY, DocStatus.NEEDS_REVIEW, DocStatus.NEEDS_MANUAL, DocStatus.CONFIRMED}


class FieldsIn(BaseModel):
    doc_type: DocType | None = None  # required for manual entry of an unclassified bill
    fields: dict[str, Any] | None = None  # bill fields in paise; omitted = confirm as read
    dismissed: list[str] = Field(default_factory=list)  # rule ids marked "Not a problem"


class Ids(BaseModel):
    ids: list[int]


def _settings(request: Request) -> Settings:
    s: Settings = request.app.state.effective_settings()
    return s


def _check_out(c: Check | CheckResult, dismissed: bool = False) -> dict[str, Any]:
    over = None
    if c.result == "fail":
        exp, act = money_value(c.expected), money_value(c.actual)
        if exp is not None and act is not None and act > exp:
            over = act - exp
    return {
        "rule_id": c.rule_id, "rule_version": c.rule_version, "result": c.result,
        "message": c.message, "expected": c.expected, "actual": c.actual,
        "dismissed": getattr(c, "dismissed", dismissed), "overcharge_paise": over,
    }  # fmt: skip


ORDER = {"fail": 0, "warn": 1, "pass": 2}


def _sorted_checks(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(rows, key=lambda c: (c["dismissed"], ORDER.get(c["result"], 3), c["rule_id"]))


def _parse_bill(doc_type: str, fields: dict[str, Any]) -> FoodBill | GstInvoice:
    model = FoodBill if doc_type == "food_delivery" else GstInvoice
    try:
        return model.model_validate({**fields, "doc_type": doc_type})
    except ValidationError as exc:
        first = exc.errors()[0]
        where = ".".join(str(p) for p in first["loc"])
        raise HTTPException(422, f"{where}: {first['msg']}") from exc


def _current_fields(s: Session, doc: Document) -> tuple[dict[str, Any] | None, dict[str, float]]:
    bill = s.scalar(select(Bill).where(Bill.document_id == doc.id))
    ex = s.scalar(
        select(Extraction).where(Extraction.document_id == doc.id, Extraction.status == "ok")
    )
    confidence = json.loads(ex.confidence_json) if ex else {}
    if bill is not None:
        return json.loads(bill.fields_json), confidence
    if ex is not None:
        return json.loads(ex.fields_json), confidence
    return None, confidence


def _prefill_draft(
    s: Session, doc: Document
) -> tuple[dict[str, Any] | None, dict[str, float], str]:
    """Fields pre-filled by rules when the AI couldn't read the bill (never confirmed alone)."""
    ex = s.scalar(
        select(Extraction).where(Extraction.document_id == doc.id, Extraction.status == "prefill")
    )
    if ex is None:
        return None, {}, ""
    warnings = [n for n in ex.notes.split("; ") if "rupees" in n]
    return json.loads(ex.fields_json), json.loads(ex.confidence_json), " ".join(warnings)


def _run(
    s: Session, doc: Document, bill: FoodBill | GstInvoice, settings: Settings
) -> list[CheckResult]:
    ruleset = load_ruleset(settings.rules_dir, bill.doc_type)
    return run_checks(bill, ruleset, history_for(s, doc), settings.home_state)


def _doc_or_404(s: Session, doc_id: int) -> Document:
    doc = s.get(Document, doc_id)
    if doc is None:
        raise HTTPException(404, "Bill not found.")
    return doc


# ------------------------------------------------------------------ review


@router.get("/documents/{doc_id}/review")
def review(request: Request, doc_id: int) -> dict[str, Any]:
    with request.app.state.sessions() as s:
        doc = _doc_or_404(s, doc_id)
        fields, confidence = _current_fields(s, doc)
        prefilled: list[str] = []
        warning = ""
        if fields is None:
            fields, confidence, warning = _prefill_draft(s, doc)
            prefilled = sorted(confidence)
        pages = list(
            s.scalars(select(Page).where(Page.document_id == doc_id).order_by(Page.page_no))
        )
        page_data = [{"page_no": p.page_no, "lines": json.loads(p.lines_json)} for p in pages]
        boxes: dict[str, Any] = {}
        if fields and not prefilled and doc.doc_type in ("food_delivery", "gst_invoice"):
            boxes = highlights(bill_from_json(json.dumps(fields), doc.doc_type), page_data)
        checks = [
            _check_out(c) for c in s.scalars(select(Check).where(Check.document_id == doc_id))
        ]
        n_corrections = len(
            s.scalars(select(Correction).where(Correction.document_id == doc_id)).all()
        )
        return {
            "document": {
                "id": doc.id,
                "filename": doc.filename,
                "status": doc.status,
                "status_reason": doc.status_reason,
                "doc_type": doc.doc_type,
                "is_synthetic": doc.is_synthetic,
                "source": doc.source,
            },  # fmt: skip
            "fields": fields,
            "prefilled": prefilled,  # non-empty: a rules-only draft the user must check
            "prefill_warning": warning,
            "confidence": confidence,
            "review_confidence": _settings(request).review_confidence,
            "highlights": boxes,
            "checks": _sorted_checks(checks),
            "pages": [
                {
                    "page_no": p.page_no,
                    "width": p.width,
                    "height": p.height,
                    "has_image": bool(p.image_key),
                    "text_source": p.text_source,
                    "ocr_confidence": p.ocr_confidence,
                    "hard_scan": p.hard_scan,
                    "masked_text": p.masked_text or "",
                }  # fmt: skip
                for p in pages
            ],
            "corrections": n_corrections,
        }


@router.post("/documents/{doc_id}/recheck")
def recheck(request: Request, doc_id: int, body: FieldsIn) -> list[dict[str, Any]]:
    """Run the checks on edited fields without saving (live feedback while fixing)."""
    with request.app.state.sessions() as s:
        doc = _doc_or_404(s, doc_id)
        doc_type = body.doc_type or doc.doc_type
        if doc_type not in ("food_delivery", "gst_invoice") or body.fields is None:
            raise HTTPException(422, "Choose the bill type and fill in the fields first.")
        bill = _parse_bill(doc_type, body.fields)
        results = _run(s, doc, bill, _settings(request))
        return _sorted_checks([_check_out(r, r.rule_id in body.dismissed) for r in results])


def _confirm(
    s: Session, doc: Document, body: FieldsIn, settings: Settings, storage: Any = None
) -> None:
    current, _ = _current_fields(s, doc)
    doc_type = body.doc_type or doc.doc_type
    if doc_type not in ("food_delivery", "gst_invoice"):
        raise HTTPException(422, "Choose whether this is a food bill or a GST invoice.")
    fields = body.fields if body.fields is not None else current
    if fields is None:
        raise HTTPException(422, "This bill has no fields yet. Type the key fields first.")
    bill = _parse_bill(doc_type, fields)
    final_fields = json.loads(bill.model_dump_json())

    # Corrections: what the model read vs what the user saved.
    ex = s.scalar(
        select(Extraction).where(Extraction.document_id == doc.id, Extraction.status == "ok")
    )
    model_fields = json.loads(ex.fields_json) if ex else {}
    s.execute(delete(Correction).where(Correction.document_id == doc.id))
    for path, model_value, user_value in corrections(model_fields, final_fields):
        s.add(
            Correction(
                document_id=doc.id, field=path[:64], model_value=model_value, user_value=user_value
            )
        )

    # Checks are re-run on the saved values; "Not a problem" choices are kept.
    results = _run(s, doc, bill, settings)
    ruleset = load_ruleset(settings.rules_dir, doc_type)
    s.execute(delete(Check).where(Check.document_id == doc.id))
    for r in results:
        s.add(
            Check(
                document_id=doc.id,
                rule_id=r.rule_id,
                rule_version=r.rule_version,
                rules_file_version=ruleset.file_version,
                result=r.result,
                message=r.message,
                expected=r.expected[:64],
                actual=r.actual[:64],
                dismissed=r.rule_id in body.dismissed,
            )  # fmt: skip
        )

    # The confirmed bill: the only data reports and Ask FinDoc use.
    old = s.scalar(select(Bill).where(Bill.document_id == doc.id))
    if old is not None:
        s.execute(delete(BillLine).where(BillLine.bill_id == old.id))
        s.delete(old)
        s.flush()
    sm = summarize(bill)
    row = Bill(
        document_id=doc.id, doc_type=sm.doc_type, vendor=sm.vendor, platform=sm.platform,
        order_id=sm.order_id, gstin=sm.gstin, bill_no=sm.bill_no, bill_date=sm.bill_date,
        subtotal=sm.subtotal, fees=sm.fees, tax=sm.tax, discount=sm.discount, total=sm.total,
        fields_json=bill.model_dump_json(),
    )  # fmt: skip
    s.add(row)
    s.flush()
    for kind, desc, amount, rate in sm.lines:
        s.add(
            BillLine(
                bill_id=row.id, kind=kind, description=desc[:255], amount=amount, gst_rate=rate
            )
        )
    doc.doc_type = doc_type
    doc.status = DocStatus.CONFIRMED
    doc.status_reason = ""
    s.add(
        AuditLog(
            action="confirm",
            target=f"document:{doc.id}",
            details=json.dumps({"edited": body.fields is not None}),
        )
    )
    if settings.retention_days == 0 and storage is not None:
        from backend.worker.housekeeping import delete_original

        delete_original(s, storage, doc, utcnow())  # "delete right after I confirm"


@router.post("/documents/{doc_id}/confirm")
def confirm(request: Request, doc_id: int, body: FieldsIn) -> dict[str, Any]:
    with request.app.state.sessions() as s:
        doc = _doc_or_404(s, doc_id)
        if doc.status not in REVIEWABLE:
            raise HTTPException(409, "This bill isn't ready to confirm yet.")
        _confirm(s, doc, body, _settings(request), request.app.state.storage)
        s.commit()
    return review(request, doc_id)


@router.post("/documents/bulk-confirm")
def bulk_confirm(request: Request, body: Ids) -> dict[str, Any]:
    """Confirm bills as read. Only 'All correct' bills: anything with a problem needs a look."""
    done, skipped = [], []
    settings = _settings(request)
    with request.app.state.sessions() as s:
        for doc_id in body.ids:
            doc = s.get(Document, doc_id)
            if doc is None or doc.status != DocStatus.READY:
                skipped.append(doc_id)
                continue
            _confirm(s, doc, FieldsIn(), settings, request.app.state.storage)
            done.append(doc_id)
        s.commit()
    return {"confirmed": done, "skipped": skipped}


RETRYABLE = {DocStatus.NEEDS_MANUAL, DocStatus.WAITING_FOR_AI, DocStatus.FAILED}


def _retry_ai(s: Session, doc: Document) -> bool:
    """Run the AI steps again for a bill the AI couldn't read (e.g. it was down)."""
    from backend.adapters.db.models import Job, utcnow
    from backend.worker.runner import JobStatus

    if doc.status not in RETRYABLE:
        return False
    job = s.scalar(select(Job).where(Job.document_id == doc.id))
    if job is None:
        job = Job(document_id=doc.id, step="classify", status=JobStatus.QUEUED, attempts=0)
        s.add(job)
    job.step = "classify" if doc.doc_type in (None, "unsupported") else "extract"
    job.status = JobStatus.QUEUED
    job.attempts = 0
    job.run_after = utcnow()
    job.last_error = ""
    s.execute(delete(Extraction).where(Extraction.document_id == doc.id))
    s.execute(delete(Check).where(Check.document_id == doc.id))
    doc.status = DocStatus.QUEUED
    doc.status_reason = "Trying the AI again."
    return True


def _notify(request: Request) -> None:
    worker = getattr(request.app.state, "worker", None)
    if worker is not None:
        worker.notify()


@router.post("/documents/{doc_id}/retry-ai")
def retry_ai(request: Request, doc_id: int) -> dict[str, Any]:
    with request.app.state.sessions() as s:
        doc = _doc_or_404(s, doc_id)
        if not _retry_ai(s, doc):
            raise HTTPException(409, "Only bills the AI couldn't read can be sent to the AI again.")
        s.add(AuditLog(action="retry_ai", target=f"document:{doc.id}", details="{}"))
        s.commit()
    _notify(request)
    return {"status": "queued"}


@router.post("/documents/bulk-retry-ai")
def bulk_retry_ai(request: Request, body: Ids) -> dict[str, Any]:
    queued: list[int] = []
    skipped: list[int] = []
    with request.app.state.sessions() as s:
        for doc_id in body.ids:
            doc = s.get(Document, doc_id)
            (queued if doc is not None and _retry_ai(s, doc) else skipped).append(doc_id)
        s.commit()
    _notify(request)
    return {"queued": queued, "skipped": skipped}


@router.post("/documents/bulk-delete")
def bulk_delete(request: Request, body: Ids) -> JSONResponse:
    from backend.api.documents import delete_document

    deleted = []
    for doc_id in body.ids:
        try:
            delete_document(request, doc_id)
            deleted.append(doc_id)
        except HTTPException:
            pass
    return JSONResponse({"deleted": deleted})


# ------------------------------------------------------------------ bills list


@router.get("/bills")
def bills(
    request: Request,
    q: str = "",
    status: str = "",
    doc_type: str = "",
    month: str = "",
    platform: str = "",
) -> list[dict[str, Any]]:
    with request.app.state.sessions() as s:
        docs = list(s.scalars(select(Document).order_by(Document.id.desc()).limit(1000)))
        ids = [d.id for d in docs]
        confirmed = {
            b.document_id: b for b in s.scalars(select(Bill).where(Bill.document_id.in_(ids)))
        }
        extracted = {
            e.document_id: e
            for e in s.scalars(
                select(Extraction).where(Extraction.document_id.in_(ids), Extraction.status == "ok")
            )
        }
        checks: dict[int, list[Check]] = defaultdict(list)
        for c in s.scalars(select(Check).where(Check.document_id.in_(ids))):
            checks[c.document_id].append(c)
        rows = []
        for d in docs:
            fields_json = (
                confirmed[d.id].fields_json
                if d.id in confirmed
                else (extracted[d.id].fields_json if d.id in extracted else None)
            )
            sm = (
                summarize(bill_from_json(fields_json, d.doc_type))
                if fields_json and d.doc_type in ("food_delivery", "gst_invoice")
                else None
            )
            open_fails = [c for c in checks[d.id] if c.result == "fail" and not c.dismissed]
            over = sum(
                max(0, (money_value(c.actual) or 0) - (money_value(c.expected) or 0))
                for c in open_fails
                if money_value(c.actual) is not None and money_value(c.expected) is not None
            )
            rows.append({
                "id": d.id, "filename": d.filename, "status": d.status,
                "status_reason": d.status_reason,
                "doc_type": d.doc_type, "vendor": sm.vendor if sm else None,
                "platform": sm.platform if sm else None, "bill_no": sm.bill_no if sm else None,
                "bill_date": sm.bill_date.isoformat() if sm else None,
                "total": sm.total if sm else None,
                "problems": len(open_fails), "overcharge_paise": over,
                "notes": sum(c.result == "warn" and not c.dismissed for c in checks[d.id]),
                "is_synthetic": d.is_synthetic,
            })  # fmt: skip
    needle = q.casefold().strip()

    def keep(r: dict[str, Any]) -> bool:
        if needle and not any(
            needle in str(r[k] or "").casefold()
            for k in ("vendor", "filename", "bill_no", "platform")
        ):
            return False
        if status and r["status"] != status:
            return False
        if doc_type and r["doc_type"] != doc_type:
            return False
        if platform and (r["platform"] or "").casefold() != platform.casefold():
            return False
        return not (month and not (r["bill_date"] or "").startswith(month))

    return [r for r in rows if keep(r)]


# ------------------------------------------------------------------ dashboard


@router.get("/dashboard")
def dashboard(request: Request, month: str = "") -> dict[str, Any]:
    with request.app.state.sessions() as s:
        all_bills = list(s.scalars(select(Bill)))
        if not month:
            latest = max((b.bill_date for b in all_bills), default=date.today())
            month = f"{latest:%Y-%m}"
        in_month = [b for b in all_bills if f"{b.bill_date:%Y-%m}" == month]
        fee_parts = {
            "Delivery fee + GST": 0,
            "Platform fee + GST": 0,
            "Packaging": 0,
            "Surge, rain & other": 0,
        }
        for b in in_month:
            if b.doc_type != "food_delivery":
                continue
            f = FoodBill.model_validate_json(b.fields_json)
            fee_parts["Delivery fee + GST"] += f.delivery_fee + f.delivery_fee_gst
            fee_parts["Platform fee + GST"] += f.platform_fee + f.platform_fee_gst
            fee_parts["Packaging"] += f.packaging_fee
            fee_parts["Surge, rain & other"] += sum(c.amount for c in f.extra_charges)
    rows = bills(request)
    attention = [r for r in rows if r["status"] in (DocStatus.NEEDS_REVIEW, DocStatus.NEEDS_MANUAL)]
    with request.app.state.sessions() as s:
        for r in attention[:6]:
            top = s.scalars(
                select(Check).where(
                    Check.document_id == r["id"], Check.result == "fail", Check.dismissed.is_(False)
                )
            ).first()
            r["top_issue"] = (
                top.message.split(". ")[0]
                if top
                else (r["status_reason"] or "Please check this bill")
            )
    over_rows = [r for r in rows if r["overcharge_paise"]]
    return {
        "month": month,
        "spent": sum(b.total for b in in_month),
        "bills": len(in_month),
        "food_bills": sum(b.doc_type == "food_delivery" for b in in_month),
        "fees": sum(b.fees for b in in_month),
        "gst": sum(b.tax for b in in_month),
        "gst_on_invoices": sum(b.tax for b in in_month if b.doc_type == "gst_invoice"),
        "fee_breakdown": [{"label": k, "paise": v} for k, v in fee_parts.items()],
        "overcharge_paise": sum(r["overcharge_paise"] for r in over_rows),
        "overcharge_bills": len(over_rows),
        "needs_check": attention[:6],
        "needs_check_total": len(attention),
        "waiting": sum(r["status"] == DocStatus.READY for r in rows),
        "recent": [
            r for r in rows if r["status"] in REVIEWABLE or r["status"] == DocStatus.DUPLICATE_FILE
        ][:8],
    }


# ------------------------------------------------------------------ corrections export


@router.get("/corrections/export")
def export_corrections(request: Request) -> JSONResponse:
    """Corrections as new eval cases: masked bill text + the fields as the user fixed them.
    Masked text only, so no personal details leave the vault."""
    cases = []
    with request.app.state.sessions() as s:
        doc_ids = sorted({c.document_id for c in s.scalars(select(Correction))})
        for doc_id in doc_ids:
            doc = s.get(Document, doc_id)
            bill = s.scalar(select(Bill).where(Bill.document_id == doc_id))
            if doc is None or bill is None:
                continue
            pages = s.scalars(select(Page).where(Page.document_id == doc_id).order_by(Page.page_no))
            cases.append({
                "doc_type": doc.doc_type,
                "masked_text": "\n\n".join(p.masked_text or "" for p in pages),
                "expected_fields": json.loads(bill.fields_json),
                "corrected": [
                    {"field": c.field, "model": c.model_value, "user": c.user_value}
                    for c in s.scalars(select(Correction).where(Correction.document_id == doc_id))
                ],
            })  # fmt: skip
    return JSONResponse(
        {"cases": cases},
        headers={"Content-Disposition": 'attachment; filename="findoc-corrections.json"'},
    )
