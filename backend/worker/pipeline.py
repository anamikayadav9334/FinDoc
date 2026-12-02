"""The ordered pipeline steps. Later milestones append read, mask, classify, extract,
validate and route; each step is idempotent so re-running it is always safe."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from backend.adapters.db.models import Bill, Check, Document, Extraction, Page, PiiVault
from backend.adapters.llm.prompts import load_prompt
from backend.adapters.llm.router import LlmUnavailable
from backend.adapters.llm.router import Request as LlmRequest
from backend.adapters.ocr.models import ensure_models
from backend.adapters.pii.presidio import get_detector
from backend.adapters.rules_files import load_ruleset
from backend.adapters.storage.local import FileStorage, file_key
from backend.config import Settings
from backend.core.pipeline.classify import classify_rules
from backend.core.pipeline.extract import (
    boxes_to_redact,
    ground_confidence,
    infer_flags,
    redact_image,
    repair_gstins,
)
from backend.core.pipeline.intake import (
    EXTENSION,
    MIME,
    FileKind,
    IntakeLimits,
    IntakeRejected,
    check_size,
    inspect,
)
from backend.core.pipeline.mask import find_leaks, mask_pages
from backend.core.pipeline.prefill import prefill
from backend.core.rules.engine import ListHistory, run_checks
from backend.core.schemas import SCHEMA_VERSION, FoodBill, GstInvoice
from backend.core.schemas.extraction import (
    ClassifyOut,
    FoodOut,
    GstOut,
    to_food_bill,
    to_gst_invoice,
)
from backend.worker.read_task import PageRead, ReadConfig, read_image, read_pdf_page
from backend.worker.sandbox import SandboxCrashed, SandboxTimeout, run_isolated

log = logging.getLogger("findoc.pipeline")

KIND_BY_MIME = {mime: kind for kind, mime in MIME.items()}


class DocStatus:
    QUEUED = "queued"
    CHECKING_FILE = "checking_file"
    READING = "reading"
    MASKING = "masking"
    CLASSIFYING = "classifying"
    EXTRACTING = "extracting"
    EXTRACTED = "extracted"  # fields read (only final when later steps are absent)
    CHECKING = "checking"
    READY = "ready"  # all checks pass, every key field confident: one-click confirm
    NEEDS_REVIEW = "needs_review"
    CONFIRMED = "confirmed"
    UNSUPPORTED = "unsupported"
    NEEDS_MANUAL = "needs_manual"
    WAITING_FOR_AI = "waiting_for_ai"  # AI busy/unreachable: retried automatically
    RECEIVED = "received"  # passed every step that exists so far (M2: intake only)
    REJECTED = "rejected"
    DUPLICATE_FILE = "duplicate_file"
    FAILED = "failed"

    TERMINAL = frozenset(
        {
            RECEIVED,
            REJECTED,
            DUPLICATE_FILE,
            FAILED,
            EXTRACTED,
            UNSUPPORTED,
            NEEDS_MANUAL,
            READY,
            NEEDS_REVIEW,
            CONFIRMED,
        }  # fmt: skip
    )


@dataclass(frozen=True)
class StepContext:
    settings: Settings
    storage: FileStorage
    llm: Any = None  # LlmRouter; every AI call goes through it


@dataclass(frozen=True)
class StepOutcome:
    """`stop_status` ends the pipeline early with that document status."""

    stop_status: str | None = None
    reason: str = ""


StepFn = Callable[[StepContext, Session, Document], StepOutcome]


def limits_for(settings: Settings) -> IntakeLimits:
    return IntakeLimits(
        max_bytes=settings.max_file_mb * 1_048_576,
        max_pages=settings.max_pages,
        max_pixels=settings.max_megapixels * 1_000_000,
    )


def document_file_key(doc: Document) -> str:
    return file_key(doc.sha256, EXTENSION[KIND_BY_MIME[doc.mime]])


def step_intake(ctx: StepContext, session: Session, doc: Document) -> StepOutcome:
    kind = KIND_BY_MIME[doc.mime]
    data = ctx.storage.get(document_file_key(doc))
    limits = limits_for(ctx.settings)
    try:
        check_size(len(data), limits)
        insp = run_isolated(inspect, data, kind, limits, timeout=ctx.settings.intake_timeout_s)
    except IntakeRejected as exc:
        return StepOutcome(DocStatus.REJECTED, str(exc))
    except SandboxTimeout:
        return StepOutcome(DocStatus.REJECTED, "The file took too long to open; it may be damaged.")
    except SandboxCrashed:
        return StepOutcome(DocStatus.REJECTED, "The file could not be opened safely.")
    doc.pages = insp.pages

    earlier = session.scalar(
        select(Document)
        .where(
            Document.sha256 == doc.sha256,
            Document.id < doc.id,
            Document.status.not_in(
                [DocStatus.REJECTED, DocStatus.FAILED, DocStatus.DUPLICATE_FILE]
            ),
        )
        .order_by(Document.id)
        .limit(1)
    )
    if earlier is not None:
        doc.duplicate_of = earlier.id
        return StepOutcome(
            DocStatus.DUPLICATE_FILE,
            f"Same file as bill #{earlier.id} ({earlier.filename}); "
            "its result is reused at no cost.",
        )
    return StepOutcome()


def page_image_key(doc: Document, page_no: int) -> str:
    return f"{doc.sha256}.p{page_no}.jpg"


def read_config(settings: Settings) -> ReadConfig:
    have_models = ensure_models(settings.ocr_models_dir, allow_download=settings.ocr_model_download)
    return ReadConfig(
        dpi=settings.render_dpi,
        models_dir=settings.ocr_models_dir if have_models else None,
        hard_scan_confidence=settings.ocr_hard_scan_confidence,
    )


def _unreadable_page(page_no: int, why: str) -> PageRead:
    return PageRead(
        page_no=page_no, text_source="ocr", text="", lines=[], ocr_confidence=None,
        hard_scan=True, width=0, height=0, engine=why, image_jpeg=b"",
    )  # fmt: skip


def step_read(ctx: StepContext, session: Session, doc: Document) -> StepOutcome:
    """Steps 3-4: prepare each page and read its text (PDF text layer, else OCR).

    A page that times out or crashes the reader is stored as an unreadable hard scan
    rather than failing the bill, so the user can still review it by hand.
    """
    kind = KIND_BY_MIME[doc.mime]
    data = ctx.storage.get(document_file_key(doc))
    cfg = read_config(ctx.settings)
    timeout = ctx.settings.ocr_timeout_s
    results: list[PageRead] = []
    page_count = doc.pages or 1
    for index in range(page_count):
        try:
            if kind is FileKind.PDF:
                results.append(run_isolated(read_pdf_page, data, index, cfg, timeout=timeout))
            else:
                results.append(run_isolated(read_image, data, kind, cfg, timeout=timeout))
        except SandboxTimeout:
            results.append(_unreadable_page(index + 1, "timeout"))
        except SandboxCrashed:
            results.append(_unreadable_page(index + 1, "crashed"))

    # Idempotent: replace any pages from an earlier, interrupted attempt.
    session.execute(delete(Page).where(Page.document_id == doc.id))
    for r in results:
        key = page_image_key(doc, r.page_no)
        if r.image_jpeg:
            ctx.storage.put(key, r.image_jpeg)
        session.add(
            Page(
                document_id=doc.id,
                page_no=r.page_no,
                text_source=r.text_source,
                engine=r.engine,
                text=r.text,
                lines_json=json.dumps(r.lines),
                ocr_confidence=r.ocr_confidence,
                hard_scan=r.hard_scan,
                width=r.width,
                height=r.height,
                prep_json=json.dumps(r.prep),
                image_key=key if r.image_jpeg else "",
            )
        )
    log.info("document %s: read %s page(s)", doc.id, len(results))
    return StepOutcome()


class MaskingLeak(RuntimeError):
    """Masked text still contains a known personal value; nothing is saved."""


def step_mask(ctx: StepContext, session: Session, doc: Document) -> StepOutcome:
    """Step 5: replace personal data with placeholders; real values go to the encrypted
    vault. Runs on every bill, real or synthetic, in every mode."""
    pages = list(
        session.scalars(select(Page).where(Page.document_id == doc.id).order_by(Page.page_no))
    )
    result = mask_pages([p.text for p in pages], get_detector())
    leaks = [leak for text in result.pages for leak in find_leaks(text, result.values)]
    if leaks:
        raise MaskingLeak(f"{len(leaks)} value(s) survived masking")  # fail closed
    for page, masked in zip(pages, result.pages, strict=True):
        page.masked_text = masked
    session.execute(delete(PiiVault).where(PiiVault.document_id == doc.id))
    for placeholder, (kind, value) in result.vault.items():
        session.add(PiiVault(document_id=doc.id, placeholder=placeholder, kind=kind, value=value))
    counts: dict[str, int] = {}
    for kind, _ in result.vault.values():
        counts[kind] = counts.get(kind, 0) + 1
    log.info("document %s: masked %s", doc.id, counts or "nothing")
    return StepOutcome()


def _masked_text(session: Session, doc: Document) -> tuple[list[Page], str]:
    pages = list(
        session.scalars(select(Page).where(Page.document_id == doc.id).order_by(Page.page_no))
    )
    return pages, "\n\n".join(p.masked_text or "" for p in pages)


def _vault_values(session: Session, doc: Document) -> list[str]:
    return [
        v.value for v in session.scalars(select(PiiVault).where(PiiVault.document_id == doc.id))
    ]


def step_classify(ctx: StepContext, session: Session, doc: Document) -> StepOutcome:
    """Step 6: strong rule signals first (no model); only unclear bills go to tier 1."""
    _, text = _masked_text(session, doc)
    decision = classify_rules(text)
    doc_type = decision.doc_type
    if doc_type is None:
        if ctx.llm is None:
            raise RuntimeError("no AI router configured")
        try:
            result = ctx.llm.complete(
                LlmRequest(
                    task="classify",
                    prompt=load_prompt("classify", ctx.settings.prompts_dir),
                    values={"document": text},
                    is_synthetic=doc.is_synthetic,
                    tier=1,
                    document_id=doc.id,
                    known_pii=_vault_values(session, doc),
                    schema=ClassifyOut,
                    escalate=False,
                )
            )
            doc_type = result.data["doc_type"] if result.data else "unsupported"
        except LlmUnavailable:
            # Can't ask a model: lean on the stronger rule score.
            doc_type = (
                "food_delivery" if decision.food_score > decision.gst_score else "gst_invoice"
            )
    doc.doc_type = doc_type
    if doc_type == "unsupported":
        return StepOutcome(
            DocStatus.UNSUPPORTED, "This doesn't look like a food bill or GST invoice."
        )
    return StepOutcome()


def step_extract(ctx: StepContext, session: Session, doc: Document) -> StepOutcome:
    """Step 7: the model reads the masked text into the bill schema (rupees as printed);
    code converts to paise, repairs GSTINs and grounds confidence in the text. Hard scans
    also send the page image with personal details blacked out."""
    if ctx.llm is None:
        raise RuntimeError("no AI router configured")
    pages, text = _masked_text(session, doc)
    food = doc.doc_type == "food_delivery"
    hard = any(p.hard_scan for p in pages)
    known_pii = _vault_values(session, doc)

    image = None
    if hard and len(pages) == 1 and pages[0].image_key and ctx.storage.exists(pages[0].image_key):
        lines = json.loads(pages[0].lines_json)
        image = redact_image(ctx.storage.get(pages[0].image_key), boxes_to_redact(lines, known_pii))

    req = LlmRequest(
        task="extract_food" if food else "extract_gst",
        prompt=load_prompt("extract_food" if food else "extract_gst", ctx.settings.prompts_dir),
        values={"document": text},
        is_synthetic=doc.is_synthetic,
        tier=2 if hard else 1,
        document_id=doc.id,
        known_pii=known_pii,
        schema=FoodOut if food else GstOut,
        schema_version=SCHEMA_VERSION,
        image=image,
        image_redacted=image is not None,
        escalate=True,
    )
    # No writes before the AI call: an open write transaction here would block the
    # router's own usage-log and cache writes for the whole call.
    try:
        result = ctx.llm.complete(req)
    except LlmUnavailable as exc:
        if is_temporary(exc.reasons):
            raise AiTemporarilyDown(exc.reasons) from exc  # the worker waits and retries
        return ai_fallback(session, doc, text, exc.reasons)
    assert result.data is not None
    out = (FoodOut if food else GstOut).model_validate(result.data)
    bill = to_food_bill(out) if isinstance(out, FoodOut) else to_gst_invoice(out)
    repaired = repair_gstins(bill)
    inferred = infer_flags(bill, text)
    confidence = ground_confidence(bill, text, out.confidence, repaired)
    notes = [f"GSTIN repaired: {', '.join(repaired)}"] if repaired else []
    if inferred:
        notes.append(f"Read from the bill text: {', '.join(inferred)}")
    session.execute(delete(Extraction).where(Extraction.document_id == doc.id))
    session.add(
        Extraction(
            document_id=doc.id,
            status="ok",
            model=result.model,
            tier=result.tier,
            prompt_version=result.prompt_version,
            schema_version=SCHEMA_VERSION,
            fields_json=bill.model_dump_json(),
            confidence_json=json.dumps(confidence),
            notes="; ".join(notes),
            cached=result.cached,
            tokens=result.tokens_in + result.tokens_out,
            cost_paise=result.cost_paise,
        )
    )
    return StepOutcome()


class AiTemporarilyDown(RuntimeError):
    """The AI service is busy or unreachable (rate limit, 5xx, timeout, no connection)."""

    def __init__(self, reasons: list[str]) -> None:
        super().__init__("; ".join(reasons)[:500])
        self.reasons = reasons


_TEMPORARY = (
    "HTTP 429", "HTTP 408", "HTTP 500", "HTTP 502", "HTTP 503", "HTTP 504", "Timeout",
    "RateLimit", "ServiceUnavailable", "InternalServerError", "APIConnectionError",
    "ConnectionError", "skipped after repeated failures",
)  # fmt: skip


def is_temporary(reasons: list[str]) -> bool:
    """True when every model failed for a reason that usually passes (busy, down, offline).
    No candidate at all (e.g. Ollama not running) also counts: start it and FinDoc resumes."""
    return all(any(t in r for t in _TEMPORARY) for r in reasons)


def masked_text(session: Session, doc: Document) -> str:
    return _masked_text(session, doc)[1]


def ai_fallback(session: Session, doc: Document, text: str, reasons: list[str]) -> StepOutcome:
    """No AI answer: pre-fill what plain rules can find, for the user to check and finish."""
    draft = prefill(doc.doc_type or "gst_invoice", text)
    session.execute(delete(Extraction).where(Extraction.document_id == doc.id))
    session.add(
        Extraction(
            document_id=doc.id,
            status="prefill" if draft.found else "failed",
            fields_json=json.dumps(draft.fields) if draft.found else "{}",
            confidence_json=json.dumps({k: 0.5 for k in draft.found}),
            notes="; ".join([*draft.warnings, *reasons])[:2000],
        )
    )
    log.info("document %s: AI unavailable, pre-filled %d fields", doc.id, len(draft.found))
    if draft.found:
        return StepOutcome(
            DocStatus.NEEDS_MANUAL,
            f"The AI couldn't read this bill, so FinDoc filled in {len(draft.found)} fields "
            "from the bill text. Check each one against the original and fill the rest.",
        )
    return StepOutcome(
        DocStatus.NEEDS_MANUAL,
        "Couldn't read the fields reliably. Please type the key fields.",
    )


def bill_from_json(fields_json: str, doc_type: str | None) -> FoodBill | GstInvoice:
    model = FoodBill if doc_type == "food_delivery" else GstInvoice
    return model.model_validate_json(fields_json)


def _bill_of(extraction: Extraction, doc_type: str | None) -> FoodBill | GstInvoice:
    return bill_from_json(extraction.fields_json, doc_type)


def history_for(session: Session, doc: Document) -> ListHistory:
    """Earlier bills this one is compared with, in upload order, using the user's
    confirmed values where they exist. Exact file repeats and bills already found to be
    duplicates are counted once (left out)."""
    duplicates = set(
        session.scalars(
            select(Check.document_id).where(Check.rule_id == "duplicate", Check.result == "fail")
        )
    )
    rows = session.execute(
        select(Document, Extraction)
        .join(Extraction, Extraction.document_id == Document.id)
        .where(
            Document.id < doc.id,
            Extraction.status == "ok",
            Document.status.not_in(
                [DocStatus.DUPLICATE_FILE, DocStatus.REJECTED, DocStatus.FAILED]
            ),
        )
        .order_by(Document.id)
    ).all()
    confirmed = {
        b.document_id: b.fields_json
        for b in session.scalars(select(Bill).where(Bill.document_id < doc.id))
    }
    return ListHistory(
        [
            bill_from_json(confirmed.get(d.id, e.fields_json), d.doc_type)
            for d, e in rows
            if d.id not in duplicates
        ]
    )


def step_validate(ctx: StepContext, session: Session, doc: Document) -> StepOutcome:
    """Step 8: every money check in plain Python, against the rules in force on the bill date."""
    extraction = session.scalar(
        select(Extraction).where(Extraction.document_id == doc.id, Extraction.status == "ok")
    )
    if extraction is None or doc.doc_type is None:
        return StepOutcome(DocStatus.NEEDS_MANUAL, "No extracted fields to check.")
    bill = _bill_of(extraction, doc.doc_type)
    ruleset = load_ruleset(ctx.settings.rules_dir, doc.doc_type)
    results = run_checks(bill, ruleset, history_for(session, doc), ctx.settings.home_state)
    session.execute(delete(Check).where(Check.document_id == doc.id))
    for r in results:
        session.add(
            Check(
                document_id=doc.id,
                rule_id=r.rule_id,
                rule_version=r.rule_version,
                rules_file_version=ruleset.file_version,
                result=r.result,
                message=r.message,
                expected=r.expected[:64],
                actual=r.actual[:64],
            )  # fmt: skip
        )
    return StepOutcome()


def step_route(ctx: StepContext, session: Session, doc: Document) -> StepOutcome:
    """Step 9: ready for one-click confirm only if every check passes and every key field
    is confident; otherwise needs review with the reasons."""
    checks = list(session.scalars(select(Check).where(Check.document_id == doc.id)))
    extraction = session.scalar(
        select(Extraction).where(Extraction.document_id == doc.id, Extraction.status == "ok")
    )
    confidence = json.loads(extraction.confidence_json) if extraction else {}
    threshold = ctx.settings.review_confidence
    failed = [c for c in checks if c.result == "fail"]
    unclear = sorted(k for k, v in confidence.items() if v < threshold)
    reasons = []
    if failed:
        reasons.append(f"{len(failed)} possible error{'s' if len(failed) > 1 else ''} found")
    if unclear:
        reasons.append(f"check {', '.join(f.replace('_', ' ') for f in unclear)}")
    if reasons:
        return StepOutcome(DocStatus.NEEDS_REVIEW, "; ".join(reasons).capitalize() + ".")
    warned = [c for c in checks if c.result == "warn"]
    note = f"{len(warned)} note{'s' if len(warned) > 1 else ''} to look at." if warned else ""
    return StepOutcome(DocStatus.READY, note)


# (step name, function, document status while it runs)
STEPS: list[tuple[str, StepFn, str]] = [
    ("intake", step_intake, DocStatus.CHECKING_FILE),
    ("read", step_read, DocStatus.READING),
    ("mask", step_mask, DocStatus.MASKING),
    ("classify", step_classify, DocStatus.CLASSIFYING),
    ("extract", step_extract, DocStatus.EXTRACTING),
    ("validate", step_validate, DocStatus.CHECKING),
    ("route", step_route, DocStatus.CHECKING),
]
FIRST_STEP = STEPS[0][0]


def final_status() -> str:
    """Status after the last step that exists (later milestones add more steps)."""
    names = [s[0] for s in STEPS]
    return DocStatus.EXTRACTED if "extract" in names else DocStatus.RECEIVED


DONE = "done"


def next_step(name: str) -> str:
    names = [s[0] for s in STEPS]
    i = names.index(name)
    return names[i + 1] if i + 1 < len(names) else DONE


def get_step(name: str) -> tuple[StepFn, str]:
    for step_name, fn, status in STEPS:
        if step_name == name:
            return fn, status
    raise KeyError(name)


__all__ = [
    "DONE",
    "final_status",
    "FIRST_STEP",
    "STEPS",
    "DocStatus",
    "FileKind",
    "StepContext",
    "StepOutcome",
    "document_file_key",
    "get_step",
    "limits_for",
    "next_step",
    "page_image_key",
]
